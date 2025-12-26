"""CDC Manager service for managing CDC pipelines."""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional

from ingestion.models import Connection, Pipeline, PipelineStatus, FullLoadStatus, CDCStatus, PipelineMode
from ingestion.kafka_connect_client import KafkaConnectClient
from ingestion.debezium_config import DebeziumConfigGenerator
from ingestion.sink_config import SinkConfigGenerator
from ingestion.transfer import DataTransfer
from ingestion.connectors import SQLServerConnector, PostgreSQLConnector
from ingestion.schema_service import SchemaService

logger = logging.getLogger(__name__)


class CDCManager:
    """Manages CDC pipeline lifecycle and operations."""
    
    def __init__(
        self,
        kafka_connect_url: str = "http://localhost:8083",
        connection_store: Optional[Dict[str, Connection]] = None
    ):
        """Initialize CDC Manager.
        
        Args:
            kafka_connect_url: Kafka Connect REST API URL
            connection_store: Dictionary to store connections (in-memory for now)
        """
        self.kafka_client = KafkaConnectClient(base_url=kafka_connect_url)
        self.connection_store = connection_store or {}
        self.pipeline_store: Dict[str, Pipeline] = {}
        self.schema_service = SchemaService()
        self.schema_service = SchemaService()
    
    def add_connection(self, connection: Connection) -> None:
        """Add a connection to the store.
        
        Args:
            connection: Connection object to add
        """
        self.connection_store[connection.id] = connection
        logger.info(f"Added connection: {connection.name} ({connection.id})")
    
    def get_connection(self, connection_id: str) -> Optional[Connection]:
        """Get connection by ID.
        
        Args:
            connection_id: Connection ID
            
        Returns:
            Connection object or None if not found
        """
        return self.connection_store.get(connection_id)
    
    def create_pipeline(
        self,
        pipeline: Pipeline,
        source_connection: Connection,
        target_connection: Connection
    ) -> Pipeline:
        """Create a new CDC pipeline.
        
        Args:
            pipeline: Pipeline object
            source_connection: Source database connection
            target_connection: Target database connection
            
        Returns:
            Created pipeline
        """
        # Store connections
        self.add_connection(source_connection)
        self.add_connection(target_connection)
        
        # Store pipeline
        self.pipeline_store[pipeline.id] = pipeline
        
        logger.info(f"Created pipeline: {pipeline.name} ({pipeline.id})")
        return pipeline
    
    def start_pipeline(self, pipeline_id: str) -> Dict[str, Any]:
        """Start a CDC pipeline.
        
        This orchestrates:
        1. Full load (if enabled)
        2. LSN capture
        3. Debezium connector creation
        4. Sink connector creation
        
        Args:
            pipeline_id: Pipeline ID
            
        Returns:
            Dictionary with startup results
        """
        pipeline = self.pipeline_store.get(pipeline_id)
        if not pipeline:
            raise ValueError(f"Pipeline not found: {pipeline_id}")
        
        source_connection = self.get_connection(pipeline.source_connection_id)
        target_connection = self.get_connection(pipeline.target_connection_id)
        
        if not source_connection or not target_connection:
            raise ValueError("Source or target connection not found")
        
        result = {
            "pipeline_id": pipeline_id,
            "full_load": {},
            "debezium_connector": {},
            "sink_connector": {},
            "kafka_topics": [],
            "status": "STARTING"
        }
        
        try:
            # Update pipeline status
            pipeline.status = PipelineStatus.STARTING
            pipeline.full_load_status = FullLoadStatus.NOT_STARTED
            pipeline.cdc_status = CDCStatus.STARTING
            
            # Determine pipeline mode
            mode = pipeline.mode
            if isinstance(mode, str):
                mode = PipelineMode(mode)
            
            # Step 0: Auto-create target schema/tables if enabled
            if pipeline.auto_create_target:
                logger.info(f"Auto-creating target schema/tables for pipeline: {pipeline.name}")
                try:
                    self._auto_create_target_schema(
                        pipeline=pipeline,
                        source_connection=source_connection,
                        target_connection=target_connection
                    )
                except Exception as e:
                    logger.warning(f"Auto-create target schema failed (continuing anyway): {e}")
            
            # Step 1: Run full load if mode requires it
            if mode in [PipelineMode.FULL_LOAD_ONLY, PipelineMode.FULL_LOAD_AND_CDC]:
                logger.info(f"Starting full load for pipeline: {pipeline.name} (mode: {mode.value})")
                pipeline.full_load_status = FullLoadStatus.IN_PROGRESS
                
                full_load_result = self._run_full_load(
                    pipeline=pipeline,
                    source_connection=source_connection,
                    target_connection=target_connection
                )
                
                result["full_load"] = full_load_result
                
                if full_load_result.get("success"):
                    pipeline.full_load_status = FullLoadStatus.COMPLETED
                    pipeline.full_load_lsn = full_load_result.get("lsn")
                    logger.info(f"Full load completed. LSN: {pipeline.full_load_lsn}")
                else:
                    pipeline.full_load_status = FullLoadStatus.FAILED
                    raise Exception(f"Full load failed: {full_load_result.get('error')}")
            
            # If mode is FULL_LOAD_ONLY, skip CDC setup
            if mode == PipelineMode.FULL_LOAD_ONLY:
                logger.info(f"Pipeline mode is FULL_LOAD_ONLY, skipping CDC setup")
                pipeline.cdc_status = CDCStatus.NOT_STARTED
                pipeline.status = PipelineStatus.RUNNING
                result["status"] = "RUNNING"
                result["message"] = "Full load completed. CDC is disabled for this pipeline."
                return result
            
            # Step 2: Generate and create Debezium connector (for CDC modes)
            logger.info(f"Creating Debezium connector for pipeline: {pipeline.name} (mode: {mode.value})")
            
            # Determine snapshot mode based on mode and full load status
            if mode == PipelineMode.CDC_ONLY:
                snapshot_mode = "never"  # CDC only - no snapshot, start streaming immediately
            elif pipeline.full_load_lsn:
                snapshot_mode = "initial_only"  # Full load done - only schema, skip data
            else:
                snapshot_mode = "initial"  # No full load - capture initial snapshot
            
            debezium_config = DebeziumConfigGenerator.generate_source_config(
                pipeline_name=pipeline.name,
                source_connection=source_connection,
                source_database=pipeline.source_database,
                source_schema=pipeline.source_schema,
                source_tables=pipeline.source_tables,
                full_load_lsn=pipeline.full_load_lsn,
                snapshot_mode=snapshot_mode
            )
            
            debezium_connector_name = DebeziumConfigGenerator.generate_connector_name(
                pipeline_name=pipeline.name,
                database_type=source_connection.database_type,
                schema=pipeline.source_schema
            )
            
            # Delete existing connector if it exists
            try:
                self.kafka_client.delete_connector(debezium_connector_name)
            except Exception:
                pass  # Ignore if doesn't exist
            
            # Create Debezium connector
            self.kafka_client.create_connector(
                connector_name=debezium_connector_name,
                config=debezium_config
            )
            
            # Wait for connector to start
            if not self.kafka_client.wait_for_connector(
                connector_name=debezium_connector_name,
                target_state="RUNNING",
                max_wait_seconds=60
            ):
                raise Exception(f"Debezium connector failed to start: {debezium_connector_name}")
            
            pipeline.debezium_connector_name = debezium_connector_name
            pipeline.debezium_config = debezium_config
            
            result["debezium_connector"] = {
                "name": debezium_connector_name,
                "status": "RUNNING"
            }
            
            # Step 3: Wait for topics to be created and discover them
            logger.info("Waiting for Kafka topics to be created...")
            time.sleep(5)  # Wait for Debezium to create topics
            
            kafka_topics = self._discover_kafka_topics(pipeline.name, pipeline.source_tables)
            pipeline.kafka_topics = kafka_topics
            result["kafka_topics"] = kafka_topics
            
            logger.info(f"Discovered {len(kafka_topics)} Kafka topics")
            
            # Step 4: Generate and create Sink connector
            logger.info(f"Creating Sink connector for pipeline: {pipeline.name}")
            
            sink_config = SinkConfigGenerator.generate_sink_config(
                connector_name="",  # Will be generated
                target_connection=target_connection,
                target_database=pipeline.target_database or target_connection.database,
                target_schema=pipeline.target_schema or target_connection.schema or "public",
                kafka_topics=kafka_topics
            )
            
            sink_connector_name = SinkConfigGenerator.generate_connector_name(
                pipeline_name=pipeline.name,
                database_type=target_connection.database_type,
                schema=pipeline.target_schema or target_connection.schema or "public"
            )
            
            # Delete existing connector if it exists
            try:
                self.kafka_client.delete_connector(sink_connector_name)
            except Exception:
                pass
            
            # Create Sink connector
            self.kafka_client.create_connector(
                connector_name=sink_connector_name,
                config=sink_config
            )
            
            # Wait for connector to start
            if not self.kafka_client.wait_for_connector(
                connector_name=sink_connector_name,
                target_state="RUNNING",
                max_wait_seconds=60
            ):
                raise Exception(f"Sink connector failed to start: {sink_connector_name}")
            
            pipeline.sink_connector_name = sink_connector_name
            pipeline.sink_config = sink_config
            pipeline.cdc_status = CDCStatus.RUNNING
            pipeline.status = PipelineStatus.RUNNING
            
            result["sink_connector"] = {
                "name": sink_connector_name,
                "status": "RUNNING"
            }
            result["status"] = "RUNNING"
            
            logger.info(f"Pipeline started successfully: {pipeline.name}")
            
        except Exception as e:
            logger.error(f"Failed to start pipeline {pipeline_id}: {e}", exc_info=True)
            pipeline.status = PipelineStatus.ERROR
            pipeline.cdc_status = CDCStatus.ERROR
            result["status"] = "ERROR"
            result["error"] = str(e)
            raise
        
        return result
    
    def _run_full_load(
        self,
        pipeline: Pipeline,
        source_connection: Connection,
        target_connection: Connection
    ) -> Dict[str, Any]:
        """Run full load for pipeline.
        
        Args:
            pipeline: Pipeline object
            source_connection: Source connection
            target_connection: Target connection
            
        Returns:
            Full load result dictionary
        """
        try:
            # Initialize connectors
            source_config = source_connection.get_connection_config()
            target_config = target_connection.get_connection_config()
            
            if source_connection.database_type == "postgresql":
                source_connector = PostgreSQLConnector(source_config)
            elif source_connection.database_type in ["sqlserver", "mssql"]:
                source_connector = SQLServerConnector(source_config)
            else:
                raise ValueError(f"Unsupported source database type: {source_connection.database_type}")
            
            if target_connection.database_type == "postgresql":
                target_connector = PostgreSQLConnector(target_config)
            elif target_connection.database_type in ["sqlserver", "mssql"]:
                target_connector = SQLServerConnector(target_config)
            else:
                raise ValueError(f"Unsupported target database type: {target_connection.database_type}")
            
            # Initialize data transfer
            transfer = DataTransfer(source_connector, target_connector)
            
            # Transfer all tables
            transfer_result = transfer.transfer_tables(
                tables=pipeline.source_tables,
                source_database=pipeline.source_database,
                source_schema=pipeline.source_schema,
                target_database=pipeline.target_database or target_connection.database,
                target_schema=pipeline.target_schema or target_connection.schema or "public",
                transfer_schema=True,
                transfer_data=True,
                batch_size=10000
            )
            
            # Capture LSN after full load
            lsn_info = source_connector.extract_lsn_offset(database=pipeline.source_database)
            
            return {
                "success": True,
                "tables_transferred": transfer_result["tables_successful"],
                "total_rows": transfer_result["total_rows_transferred"],
                "lsn": lsn_info.get("lsn"),
                "offset": lsn_info.get("offset"),
                "timestamp": lsn_info.get("timestamp")
            }
            
        except Exception as e:
            logger.error(f"Full load failed: {e}", exc_info=True)
            return {
                "success": False,
                "error": str(e)
            }
    
    def _discover_kafka_topics(
        self,
        pipeline_name: str,
        tables: List[str]
    ) -> List[str]:
        """Discover Kafka topics created by Debezium.
        
        Args:
            pipeline_name: Pipeline name (database.server.name)
            tables: List of source tables
            
        Returns:
            List of Kafka topic names
        """
        # Generate expected topic names
        # Format: {pipeline_name}.{schema}.{table}
        topics = []
        for table in tables:
            # We need to know the schema - for now, use the pattern
            # In a real implementation, we'd query Kafka for topics
            topic = DebeziumConfigGenerator.get_topic_name(
                pipeline_name=pipeline_name,
                schema="public",  # Default schema - should be from pipeline
                table=table
            )
            topics.append(topic)
        
        return topics
    
    def _auto_create_target_schema(
        self,
        pipeline: Pipeline,
        source_connection: Connection,
        target_connection: Connection
    ) -> None:
        """Auto-create target schema and tables if enabled.
        
        Args:
            pipeline: Pipeline object
            source_connection: Source connection
            target_connection: Target connection
        """
        try:
            target_schema = pipeline.target_schema or target_connection.schema or ("public" if target_connection.database_type == "postgresql" else "dbo")
            target_database = pipeline.target_database or target_connection.database
            
            # Create target schema if it doesn't exist
            schema_result = self.schema_service.create_target_schema(
                connection_id=target_connection.id,
                schema_name=target_schema,
                database=target_database
            )
            
            if schema_result.get("success"):
                if schema_result.get("created"):
                    logger.info(f"Created target schema: {target_schema}")
                else:
                    logger.info(f"Target schema already exists: {target_schema}")
            else:
                logger.warning(f"Failed to create target schema: {schema_result.get('error')}")
            
            # Create target tables
            for source_table in pipeline.source_tables:
                # Get target table name from mapping
                target_table = pipeline.target_table_mapping.get(source_table, source_table) if pipeline.target_table_mapping else source_table
                
                # Check if table exists
                try:
                    table_schema = self.schema_service.connection_service.get_table_schema(
                        target_connection.id,
                        target_table,
                        database=target_database,
                        schema=target_schema
                    )
                    
                    if table_schema.get("success"):
                        logger.info(f"Target table {target_table} already exists, skipping creation")
                        continue
                except Exception:
                    # Table doesn't exist, create it
                    pass
                
                # Create table
                table_result = self.schema_service.create_target_table(
                    source_connection_id=source_connection.id,
                    target_connection_id=target_connection.id,
                    table_name=source_table,
                    source_database=pipeline.source_database,
                    source_schema=pipeline.source_schema,
                    target_database=target_database,
                    target_schema=target_schema,
                    target_table_name=target_table
                )
                
                if table_result.get("success"):
                    logger.info(f"Created target table: {target_table}")
                else:
                    logger.warning(f"Failed to create target table {target_table}: {table_result.get('error')}")
                    
        except Exception as e:
            logger.error(f"Error in auto-create target schema: {e}", exc_info=True)
            # Don't fail pipeline if auto-create fails - let it continue
    
    def stop_pipeline(self, pipeline_id: str) -> Dict[str, Any]:
        """Stop a CDC pipeline.
        
        Args:
            pipeline_id: Pipeline ID
            
        Returns:
            Stop result dictionary
        """
        pipeline = self.pipeline_store.get(pipeline_id)
        if not pipeline:
            raise ValueError(f"Pipeline not found: {pipeline_id}")
        
        result = {
            "pipeline_id": pipeline_id,
            "debezium_stopped": False,
            "sink_stopped": False,
            "status": "STOPPING"
        }
        
        try:
            pipeline.status = PipelineStatus.STOPPING
            
            # Stop Debezium connector
            if pipeline.debezium_connector_name:
                try:
                    self.kafka_client.pause_connector(pipeline.debezium_connector_name)
                    result["debezium_stopped"] = True
                except Exception as e:
                    logger.warning(f"Failed to pause Debezium connector: {e}")
            
            # Stop Sink connector
            if pipeline.sink_connector_name:
                try:
                    self.kafka_client.pause_connector(pipeline.sink_connector_name)
                    result["sink_stopped"] = True
                except Exception as e:
                    logger.warning(f"Failed to pause Sink connector: {e}")
            
            pipeline.status = PipelineStatus.STOPPED
            pipeline.cdc_status = CDCStatus.STOPPED
            result["status"] = "STOPPED"
            
            logger.info(f"Pipeline stopped: {pipeline.name}")
            
        except Exception as e:
            logger.error(f"Failed to stop pipeline {pipeline_id}: {e}", exc_info=True)
            pipeline.status = PipelineStatus.ERROR
            result["status"] = "ERROR"
            result["error"] = str(e)
            raise
        
        return result
    
    def get_pipeline_status(self, pipeline_id: str) -> Dict[str, Any]:
        """Get pipeline status.
        
        Args:
            pipeline_id: Pipeline ID
            
        Returns:
            Pipeline status dictionary
        """
        pipeline = self.pipeline_store.get(pipeline_id)
        if not pipeline:
            raise ValueError(f"Pipeline not found: {pipeline_id}")
        
        status = {
            "pipeline_id": pipeline_id,
            "name": pipeline.name,
            "status": pipeline.status,
            "full_load_status": pipeline.full_load_status,
            "cdc_status": pipeline.cdc_status,
            "debezium_connector": None,
            "sink_connector": None
        }
        
        # Get Debezium connector status
        if pipeline.debezium_connector_name:
            try:
                debezium_status = self.kafka_client.get_connector_status(
                    pipeline.debezium_connector_name
                )
                status["debezium_connector"] = debezium_status
            except Exception as e:
                logger.warning(f"Failed to get Debezium connector status: {e}")
        
        # Get Sink connector status
        if pipeline.sink_connector_name:
            try:
                sink_status = self.kafka_client.get_connector_status(
                    pipeline.sink_connector_name
                )
                status["sink_connector"] = sink_status
            except Exception as e:
                logger.warning(f"Failed to get Sink connector status: {e}")
        
        return status
    
    def list_pipelines(self) -> List[Dict[str, Any]]:
        """List all pipelines.
        
        Returns:
            List of pipeline dictionaries
        """
        return [pipeline.to_dict() for pipeline in self.pipeline_store.values()]

