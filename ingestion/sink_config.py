"""Kafka Sink connector configuration generator."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from ingestion.models import Connection

logger = logging.getLogger(__name__)


class SinkConfigGenerator:
    """Generate Kafka Sink connector configurations."""
    
    @staticmethod
    def generate_sink_config(
        connector_name: str,
        target_connection: Connection,
        target_database: str,
        target_schema: str,
        kafka_topics: List[str],
        table_mapping: Optional[Dict[str, str]] = None,
        batch_size: int = 3000,
        insert_mode: str = "insert",
        pk_mode: str = "record_key"
    ) -> Dict[str, Any]:
        """Generate Kafka Sink connector configuration.
        
        Args:
            connector_name: Name of the sink connector
            target_connection: Target database connection
            target_database: Target database name
            target_schema: Target schema name
            kafka_topics: List of Kafka topics to consume
            table_mapping: Optional mapping from topic to table name
            batch_size: Batch size for inserts
            insert_mode: Insert mode (insert, upsert, update)
            pk_mode: Primary key mode (record_key, record_value, etc.)
            
        Returns:
            Sink connector configuration dictionary
        """
        database_type = target_connection.database_type.lower()
        
        if database_type == "postgresql":
            return SinkConfigGenerator._generate_postgresql_sink_config(
                connector_name=connector_name,
                connection=target_connection,
                database=target_database,
                schema=target_schema,
                topics=kafka_topics,
                table_mapping=table_mapping,
                batch_size=batch_size,
                insert_mode=insert_mode,
                pk_mode=pk_mode
            )
        elif database_type in ["sqlserver", "mssql"]:
            return SinkConfigGenerator._generate_sqlserver_sink_config(
                connector_name=connector_name,
                connection=target_connection,
                database=target_database,
                schema=target_schema,
                topics=kafka_topics,
                table_mapping=table_mapping,
                batch_size=batch_size,
                insert_mode=insert_mode,
                pk_mode=pk_mode
            )
        else:
            raise ValueError(f"Unsupported database type for Sink: {database_type}")
    
    @staticmethod
    def _generate_postgresql_sink_config(
        connector_name: str,
        connection: Connection,
        database: str,
        schema: str,
        topics: List[str],
        table_mapping: Optional[Dict[str, str]],
        batch_size: int,
        insert_mode: str,
        pk_mode: str
    ) -> Dict[str, Any]:
        """Generate PostgreSQL JDBC Sink connector configuration.
        
        Args:
            connector_name: Connector name
            connection: PostgreSQL connection
            database: Database name
            schema: Schema name
            topics: Kafka topics
            table_mapping: Topic to table mapping
            batch_size: Batch size
            insert_mode: Insert mode
            pk_mode: Primary key mode
            
        Returns:
            PostgreSQL Sink connector configuration
        """
        # Build connection URL
        connection_url = (
            f"jdbc:postgresql://{connection.host}:{connection.port}/{database}"
        )
        
        # Build topics list
        topics_list = ",".join(topics)
        
        # Extract table name from topic (format: {server}.{schema}.{table})
        # For each topic, extract the last part (table name)
        # We'll use a regex pattern in table.name.format to extract just the table name
        # Format: {schema}.${topic} where we extract table name from topic
        # Since JDBC Sink doesn't support regex directly, we'll use a Single Message Transform
        
        config = {
            "connector.class": "io.confluent.connect.jdbc.JdbcSinkConnector",
            "tasks.max": "1",
            "topics": topics_list,
            "connection.url": connection_url,
            "connection.user": connection.username,
            "connection.password": connection.password,
            "insert.mode": insert_mode,
            "pk.mode": "kafka",  # Use Kafka partition/offset as key - works with plain JSON, doesn't require schemas
            "pk.fields": "kafka_partition,kafka_offset",  # Use partition and offset as composite key
            "batch.size": str(batch_size),
            # Extract table name from topic: topic format is {server}.{schema}.{table}
            # We need to extract just the table name (last part after last dot)
            # Use regex replace SMT to set a header with table name, then use that in table.name.format
            "transforms": "extractTable",
            "transforms.extractTable.type": "org.apache.kafka.connect.transforms.RegexRouter",
            "transforms.extractTable.regex": ".*\\.([^.]+)$",  # Extract last part after last dot
            "transforms.extractTable.replacement": "$1",  # Use just the table name
            "table.name.format": f"{schema}.${{topic}}",  # This will use the transformed topic name
            "auto.create": "true",
            "auto.evolve": "true",
            "delete.enabled": "false",  # Disabled - we only do inserts
            "errors.tolerance": "all",
            "errors.log.enable": "true",
            "errors.log.include.messages": "true",
            "key.converter": "org.apache.kafka.connect.json.JsonConverter",
            "key.converter.schemas.enable": "false",
            "value.converter": "org.apache.kafka.connect.json.JsonConverter",
            "value.converter.schemas.enable": "false"  # Match Debezium output (plain JSON)
        }
        
        # Actually, RegexRouter changes the topic name, which affects routing
        # Better approach: Use a simpler table.name.format that extracts from topic
        # JDBC Sink supports ${topic} variable, but we need to extract table name
        # Let's use a different approach: calculate table name from first topic
        if topics:
            # Extract table name from first topic (assuming all topics follow same pattern)
            first_topic = topics[0]
            topic_parts = first_topic.split(".")
            if len(topic_parts) >= 3:
                table_name = topic_parts[-1]  # Last part is table name
                # Use static table name format
                config["table.name.format"] = f"{schema}.{table_name}"
                # Remove the transforms since we're using static name
                config.pop("transforms", None)
                config.pop("transforms.extractTable.type", None)
                config.pop("transforms.extractTable.regex", None)
                config.pop("transforms.extractTable.replacement", None)
        
        # If table mapping is provided, use it
        if table_mapping:
            # Build table name format based on mapping
            logger.info(f"Table mapping provided: {table_mapping}")
            # Override with mapped table name if available
            if topics and topics[0] in table_mapping:
                mapped_table = table_mapping[topics[0]]
                config["table.name.format"] = f"{schema}.{mapped_table}"
        
        return config
    
    @staticmethod
    def _generate_sqlserver_sink_config(
        connector_name: str,
        connection: Connection,
        database: str,
        schema: str,
        topics: List[str],
        table_mapping: Optional[Dict[str, str]],
        batch_size: int,
        insert_mode: str,
        pk_mode: str
    ) -> Dict[str, Any]:
        """Generate SQL Server JDBC Sink connector configuration.
        
        Args:
            connector_name: Connector name
            connection: SQL Server connection
            database: Database name
            schema: Schema name
            topics: Kafka topics
            table_mapping: Topic to table mapping
            batch_size: Batch size
            insert_mode: Insert mode
            pk_mode: Primary key mode
            
        Returns:
            SQL Server Sink connector configuration
        """
        # Build connection URL for SQL Server
        # Format: jdbc:sqlserver://host:port;databaseName=database
        connection_url = (
            f"jdbc:sqlserver://{connection.host}:{connection.port};"
            f"databaseName={database}"
        )
        
        # Build topics list
        topics_list = ",".join(topics)
        
        # Extract table name from topic (format: {server}.{schema}.{table})
        # Calculate table name from first topic
        table_name = None
        if topics:
            first_topic = topics[0]
            topic_parts = first_topic.split(".")
            if len(topic_parts) >= 3:
                table_name = topic_parts[-1]  # Last part is table name
        
        config = {
            "connector.class": "io.confluent.connect.jdbc.JdbcSinkConnector",
            "tasks.max": "1",
            "topics": topics_list,
            "connection.url": connection_url,
            "connection.user": connection.username,
            "connection.password": connection.password,
            "insert.mode": insert_mode,
            "pk.mode": "none",  # No primary key - works with schemas from Debezium envelope
            "batch.size": str(batch_size),
            # For SQL Server, use just table name (schema defaults to dbo when databaseName is in connection URL)
            # The JDBC connector interprets schema.table as database.table, so we use just the table name
            "table.name.format": table_name if table_name else "${topic}",
            "auto.create": "true",
            "auto.evolve": "true",
            "delete.enabled": "false",  # Disabled - we only do inserts
            # Extract 'after' field from Debezium envelope format
            "transforms": "extractAfter",
            "transforms.extractAfter.type": "org.apache.kafka.connect.transforms.ExtractField$Value",
            "transforms.extractAfter.field": "after",  # Extract the 'after' field from Debezium envelope
            "errors.tolerance": "all",
            "errors.log.enable": "true",
            "errors.log.include.messages": "true",
            "key.converter": "org.apache.kafka.connect.json.JsonConverter",
            "key.converter.schemas.enable": "false",
            "value.converter": "org.apache.kafka.connect.json.JsonConverter",
            "value.converter.schemas.enable": "true"  # Debezium envelope has schemas
        }
        
        # SQL Server specific settings
        if connection.additional_config.get("encrypt", False):
            config["connection.url"] += ";encrypt=true"
        else:
            config["connection.url"] += ";encrypt=false"
        
        if connection.additional_config.get("trust_server_certificate", False):
            config["connection.url"] += ";trustServerCertificate=true"
        
        return config
    
    @staticmethod
    def generate_connector_name(
        pipeline_name: str,
        database_type: str,
        schema: str
    ) -> str:
        """Generate Sink connector name.
        
        Args:
            pipeline_name: Pipeline name
            database_type: Database type
            schema: Schema name
            
        Returns:
            Connector name
        """
        # Format: sink-{pipeline_name}-{db_type}-{schema}
        db_short = "pg" if database_type == "postgresql" else "mssql"
        return f"sink-{pipeline_name.lower()}-{db_short}-{schema.lower()}"
    
    @staticmethod
    def extract_table_name_from_topic(topic_name: str) -> str:
        """Extract table name from Kafka topic name.
        
        Args:
            topic_name: Kafka topic name (format: {server}.{schema}.{table})
            
        Returns:
            Table name
        """
        # Topic format: {pipeline_name}.{schema}.{table}
        parts = topic_name.split(".")
        if len(parts) >= 3:
            return parts[-1]  # Last part is table name
        return topic_name

