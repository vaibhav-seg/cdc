"""Debezium connector configuration generator."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from ingestion.models import Connection

logger = logging.getLogger(__name__)


class DebeziumConfigGenerator:
    """Generate Debezium source connector configurations."""
    
    @staticmethod
    def generate_source_config(
        pipeline_name: str,
        source_connection: Connection,
        source_database: str,
        source_schema: str,
        source_tables: List[str],
        full_load_lsn: Optional[str] = None,
        snapshot_mode: str = "never"
    ) -> Dict[str, Any]:
        """Generate Debezium source connector configuration.
        
        Args:
            pipeline_name: Name of the pipeline (used for server name)
            source_connection: Source database connection
            source_database: Source database name
            source_schema: Source schema name
            source_tables: List of tables to capture
            full_load_lsn: LSN/offset from full load (if available)
            snapshot_mode: Snapshot mode (never, initial, etc.)
            
        Returns:
            Debezium connector configuration dictionary
        """
        database_type = source_connection.database_type.lower()
        
        if database_type == "postgresql":
            return DebeziumConfigGenerator._generate_postgresql_config(
                pipeline_name=pipeline_name,
                connection=source_connection,
                database=source_database,
                schema=source_schema,
                tables=source_tables,
                full_load_lsn=full_load_lsn,
                snapshot_mode=snapshot_mode
            )
        elif database_type in ["sqlserver", "mssql"]:
            return DebeziumConfigGenerator._generate_sqlserver_config(
                pipeline_name=pipeline_name,
                connection=source_connection,
                database=source_database,
                schema=source_schema,
                tables=source_tables,
                full_load_lsn=full_load_lsn,
                snapshot_mode=snapshot_mode
            )
        else:
            raise ValueError(f"Unsupported database type for Debezium: {database_type}")
    
    @staticmethod
    def _generate_postgresql_config(
        pipeline_name: str,
        connection: Connection,
        database: str,
        schema: str,
        tables: List[str],
        full_load_lsn: Optional[str],
        snapshot_mode: str
    ) -> Dict[str, Any]:
        """Generate PostgreSQL Debezium connector configuration.
        
        Args:
            pipeline_name: Pipeline name
            connection: PostgreSQL connection
            database: Database name
            schema: Schema name
            tables: List of tables
            full_load_lsn: LSN from full load
            snapshot_mode: Snapshot mode
            
        Returns:
            Debezium PostgreSQL connector configuration
        """
        # Build table include list
        table_include_list = ",".join([f"{schema}.{table}" for table in tables])
        
        # Generate replication slot name
        slot_name = f"{pipeline_name.lower()}_slot"
        
        # Check if we should use existing publication (e.g., cdc_publication)
        # If publication name is provided in additional_config, use it
        publication_name = connection.additional_config.get("publication_name")
        if not publication_name:
            publication_name = f"{pipeline_name.lower()}_pub"
        
        # Check if we should auto-create publication or use existing
        publication_autocreate = connection.additional_config.get("publication_autocreate", "filtered")
        
        # Fix snapshot mode - PostgreSQL valid values: always, never, initial_only, initial, custom
        # Use "initial_only" if full load done (captures schema only, no data)
        # Also handle "schema_only" which is used for SQL Server but not valid for PostgreSQL
        # For "never" mode (CDC_ONLY), keep it as "never" to start streaming immediately
        if snapshot_mode == "never":
            # CDC_ONLY mode - keep as "never" to start streaming without snapshot
            snapshot_mode = "never"
        elif snapshot_mode == "schema_only" and full_load_lsn:
            snapshot_mode = "initial_only"  # Only capture schema, skip data (already loaded)
        elif snapshot_mode == "schema_only":
            snapshot_mode = "initial"  # Default to initial if no full load
        elif full_load_lsn:
            snapshot_mode = "initial_only"  # Full load done - only schema, skip data
        
        # Use Docker hostname if specified (for Kafka Connect running in Docker)
        # Otherwise use the connection host (for local connections)
        db_hostname = connection.additional_config.get("docker_hostname", connection.host)
        
        config = {
            "connector.class": "io.debezium.connector.postgresql.PostgresConnector",
            "tasks.max": "1",
            "database.hostname": db_hostname,
            "database.port": str(connection.port),
            "database.user": connection.username,
            "database.password": connection.password,
            "database.dbname": database,
            "database.server.name": pipeline_name,
            "topic.prefix": pipeline_name,  # Required for PostgreSQL connector
            "table.include.list": table_include_list,
            "plugin.name": "pgoutput",
            "slot.name": slot_name,
            "publication.name": publication_name,
            "publication.autocreate.mode": publication_autocreate,
            "snapshot.mode": snapshot_mode,
            "snapshot.locking.mode": "none",
            # Remove unwrap transform - keep Debezium envelope format with schemas
            # Sink connector will extract 'after' field from envelope
            "key.converter": "org.apache.kafka.connect.json.JsonConverter",
            "key.converter.schemas.enable": "false",
            "value.converter": "org.apache.kafka.connect.json.JsonConverter",
            "value.converter.schemas.enable": "true",  # Keep schemas for JDBC sink
            "errors.tolerance": "all",
            "errors.log.enable": "true",
            "errors.log.include.messages": "true"
        }
        
        # If we have LSN from full load, configure starting position
        if full_load_lsn:
            logger.info(f"Using full load LSN for PostgreSQL: {full_load_lsn}")
            # Note: Debezium will automatically resume from the replication slot position
            # The snapshot mode is already set above (initial_only if full load done)
        
        return config
    
    @staticmethod
    def _generate_sqlserver_config(
        pipeline_name: str,
        connection: Connection,
        database: str,
        schema: str,
        tables: List[str],
        full_load_lsn: Optional[str],
        snapshot_mode: str
    ) -> Dict[str, Any]:
        """Generate SQL Server Debezium connector configuration.
        
        Args:
            pipeline_name: Pipeline name
            connection: SQL Server connection
            database: Database name
            schema: Schema name
            tables: List of tables
            full_load_lsn: LSN from full load
            snapshot_mode: Snapshot mode
            
        Returns:
            Debezium SQL Server connector configuration
        """
        # Build table include list
        table_include_list = ",".join([f"{schema}.{table}" for table in tables])
        
        # Build connection URL
        # SQL Server connection format: host:port;databaseName=database
        connection_url = f"{connection.host}:{connection.port};databaseName={database}"
        
        # Fix snapshot mode - SQL Server doesn't support "never", use "schema_only" if full load done
        if snapshot_mode == "never" and full_load_lsn:
            snapshot_mode = "schema_only"  # Only capture schema, skip data (already loaded)
        elif snapshot_mode == "never":
            snapshot_mode = "initial"  # Default to initial if no full load
        
        # Get SSL settings from connection config
        encrypt = connection.additional_config.get("encrypt", False)
        trust_server_cert = connection.additional_config.get("trust_server_certificate", True)
        
        config = {
            "connector.class": "io.debezium.connector.sqlserver.SqlServerConnector",
            "tasks.max": "1",
            "database.hostname": connection.host,
            "database.port": str(connection.port),
            "database.user": connection.username,
            "database.password": connection.password,
            "database.names": database,
            "database.server.name": pipeline_name,
            "topic.prefix": pipeline_name,  # Required for SQL Server connector
            "table.include.list": table_include_list,
            "snapshot.mode": snapshot_mode,
            "snapshot.isolation.mode": "snapshot",
            "database.history.skip.unparseable.ddl": "true",
            # Schema history configuration (required)
            "schema.history.internal": "io.debezium.storage.kafka.history.KafkaSchemaHistory",
            "schema.history.internal.kafka.bootstrap.servers": "kafka:29092",
            "schema.history.internal.kafka.topic": f"{pipeline_name}.schema.history.internal",
            # SSL/TLS configuration
            "database.encrypt": str(encrypt).lower(),
            "database.trustServerCertificate": str(trust_server_cert).lower(),
            "transforms": "unwrap,addOp",
            "transforms.unwrap.type": "io.debezium.transforms.ExtractNewRecordState",
            "transforms.unwrap.drop.tombstones": "false",
            "transforms.unwrap.delete.handling.mode": "rewrite",
            "transforms.addOp.type": "org.apache.kafka.connect.transforms.InsertField$Value",
            "transforms.addOp.static.field": "__op",
            "transforms.addOp.static.value": "c",
            "key.converter": "org.apache.kafka.connect.json.JsonConverter",
            "key.converter.schemas.enable": "false",
            "value.converter": "org.apache.kafka.connect.json.JsonConverter",
            "value.converter.schemas.enable": "true",  # Enable schemas to match sink connector requirement
            "errors.tolerance": "all",
            "errors.log.enable": "true",
            "errors.log.include.messages": "true"
        }
        
        # SQL Server CDC requires CDC to be enabled on the database
        # Add CDC-specific configuration
        config["database.cdc.enabled"] = "true"
        
        # If we have LSN from full load, we can't directly set it in SQL Server connector
        # The connector will use the offset storage to track position
        # We'll need to ensure the offset is set correctly
        if full_load_lsn:
            logger.info(f"Full load LSN captured: {full_load_lsn} (will be used via offset storage)")
        
        return config
    
    @staticmethod
    def generate_connector_name(
        pipeline_name: str,
        database_type: str,
        schema: str
    ) -> str:
        """Generate Debezium connector name.
        
        Args:
            pipeline_name: Pipeline name
            database_type: Database type
            schema: Schema name
            
        Returns:
            Connector name
        """
        # Format: cdc-{pipeline_name}-{db_type}-{schema}
        db_short = "pg" if database_type == "postgresql" else "mssql"
        return f"cdc-{pipeline_name.lower()}-{db_short}-{schema.lower()}"
    
    @staticmethod
    def get_topic_name(
        pipeline_name: str,
        schema: str,
        table: str
    ) -> str:
        """Get Kafka topic name for a table.
        
        Args:
            pipeline_name: Pipeline name (database.server.name)
            schema: Schema name
            table: Table name
            
        Returns:
            Kafka topic name
        """
        # Debezium topic format: {database.server.name}.{schema}.{table}
        return f"{pipeline_name}.{schema}.{table}"

