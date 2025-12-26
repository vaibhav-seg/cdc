"""Simple script to create a CDC pipeline from user credentials.

This is the main user-facing interface for creating CDC pipelines.
Users provide source and target database credentials, and the system
automatically creates all necessary Kafka Connect configurations.
"""

import logging
import sys
import uuid
from ingestion.cdc_manager import CDCManager
from ingestion.models import Connection, Pipeline

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)

def create_pipeline_from_credentials(
    # Source (PostgreSQL) credentials
    source_host: str,
    source_port: int,
    source_database: str,
    source_schema: str,
    source_user: str,
    source_password: str,
    source_tables: list,
    
    # Target (SQL Server) credentials
    target_host: str,
    target_port: int,
    target_database: str,
    target_schema: str,
    target_user: str,
    target_password: str,
    
    # Optional: Publication settings for PostgreSQL
    publication_name: str = None,
    publication_autocreate: str = "filtered",
    
    # Optional: Full load settings
    enable_full_load: bool = True,
    
    # Optional: Pipeline name
    pipeline_name: str = None
):
    """Create a CDC pipeline from database credentials.
    
    This function automatically:
    1. Creates Connection objects
    2. Creates Pipeline object
    3. Generates Debezium source connector configuration
    4. Generates JDBC Sink connector configuration
    5. Creates connectors in Kafka Connect
    6. Starts real-time CDC replication
    
    Args:
        source_host: PostgreSQL hostname/IP
        source_port: PostgreSQL port
        source_database: PostgreSQL database name
        source_schema: PostgreSQL schema name
        source_user: PostgreSQL username
        source_password: PostgreSQL password
        source_tables: List of table names to replicate
        target_host: SQL Server hostname/IP
        target_port: SQL Server port
        target_database: SQL Server database name
        target_schema: SQL Server schema name
        target_user: SQL Server username
        target_password: SQL Server password
        publication_name: PostgreSQL publication name (optional)
        publication_autocreate: Publication auto-create mode (filtered/disabled/all_tables)
        enable_full_load: Whether to perform initial full load
        pipeline_name: Custom pipeline name (optional)
        
    Returns:
        Dictionary with pipeline details and status
    """
    print("=" * 70)
    print("Creating CDC Pipeline from Credentials")
    print("=" * 70)
    
    # Generate pipeline name if not provided
    if not pipeline_name:
        pipeline_name = f"P_{source_database.upper()}_TO_{target_database.upper()}"
    
    try:
        # Initialize CDC Manager
        cdc_manager = CDCManager(kafka_connect_url="http://localhost:8083")
        
        # Create source connection
        source_connection = Connection(
            id=str(uuid.uuid4()),
            name=f"{source_database} SOURCE",
            connection_type="source",
            database_type="postgresql",
            host=source_host,
            port=source_port,
            database=source_database,
            username=source_user,
            password=source_password,
            schema=source_schema,
            additional_config={
                "publication_name": publication_name,
                "publication_autocreate": publication_autocreate
            }
        )
        
        # Create target connection
        target_connection = Connection(
            id=str(uuid.uuid4()),
            name=f"{target_database} TARGET",
            connection_type="target",
            database_type="sqlserver",
            host=target_host,
            port=target_port,
            database=target_database,
            username=target_user,
            password=target_password,
            schema=target_schema,
            additional_config={
                "encrypt": False,
                "trust_server_certificate": True
            }
        )
        
        # Create pipeline
        pipeline = Pipeline(
            id=str(uuid.uuid4()),
            name=pipeline_name,
            source_connection_id=source_connection.id,
            target_connection_id=target_connection.id,
            source_database=source_database,
            source_schema=source_schema,
            source_tables=source_tables,
            target_database=target_database,
            target_schema=target_schema,
            enable_full_load=enable_full_load
        )
        
        print(f"\n✓ Pipeline Configuration:")
        print(f"   Name: {pipeline_name}")
        print(f"   Source: {source_host}:{source_port}/{source_database}.{source_schema}")
        print(f"   Target: {target_host}:{target_port}/{target_database}.{target_schema}")
        print(f"   Tables: {', '.join(source_tables)}")
        print(f"   Full Load: {'Enabled' if enable_full_load else 'Disabled'}")
        
        # Create pipeline
        created_pipeline = cdc_manager.create_pipeline(
            pipeline=pipeline,
            source_connection=source_connection,
            target_connection=target_connection
        )
        
        print(f"\n✓ Pipeline created: {created_pipeline.id}")
        
        # Start pipeline (this automatically creates Kafka Connect configs)
        print(f"\n🚀 Starting CDC pipeline...")
        print(f"   This will automatically:")
        print(f"   1. Generate Debezium source connector configuration")
        print(f"   2. Generate JDBC Sink connector configuration")
        print(f"   3. Create connectors in Kafka Connect")
        print(f"   4. Start real-time CDC replication")
        
        result = cdc_manager.start_pipeline(created_pipeline.id)
        
        if result.get("success"):
            print(f"\n✅ CDC Pipeline started successfully!")
            print(f"\n📊 Pipeline Details:")
            print(f"   Pipeline ID: {created_pipeline.id}")
            print(f"   Debezium Connector: {result.get('debezium_connector_name', 'N/A')}")
            print(f"   Sink Connector: {result.get('sink_connector_name', 'N/A')}")
            print(f"   Kafka Topics: {', '.join(result.get('topics', []))}")
            
            return {
                "success": True,
                "pipeline_id": created_pipeline.id,
                "pipeline_name": pipeline_name,
                "debezium_connector": result.get('debezium_connector_name'),
                "sink_connector": result.get('sink_connector_name'),
                "topics": result.get('topics', [])
            }
        else:
            print(f"\n❌ Failed to start pipeline: {result.get('error', 'Unknown error')}")
            return {
                "success": False,
                "error": result.get('error', 'Unknown error')
            }
            
    except Exception as e:
        print(f"\n❌ Error: {e}")
        import traceback
        traceback.print_exc()
        return {
            "success": False,
            "error": str(e)
        }


if __name__ == "__main__":
    # Example usage
    print("CDC Pipeline Creator")
    print("=" * 70)
    print("\nThis script demonstrates automatic pipeline creation from credentials.")
    print("The system automatically generates all Kafka Connect configurations.\n")
    
    # You can modify these values or make them command-line arguments
    result = create_pipeline_from_credentials(
        # Source PostgreSQL
        source_host="72.61.241.193",
        source_port=5432,
        source_database="openmetadata_db",
        source_schema="public",
        source_user="cdc_user",
        source_password="cdc_password",
        source_tables=["cdc_test"],
        
        # Target SQL Server
        target_host="72.61.233.209",
        target_port=1433,
        target_database="cdctest",
        target_schema="dbo",
        target_user="SA",
        target_password="Sql@12345",
        
        # Optional settings
        publication_name="cdc_publication",
        publication_autocreate="disabled",
        enable_full_load=False  # Set to True for initial data load
    )
    
    if result["success"]:
        print(f"\n✅ Pipeline created and started!")
        print(f"   Pipeline ID: {result['pipeline_id']}")
        sys.exit(0)
    else:
        print(f"\n❌ Failed: {result.get('error')}")
        sys.exit(1)


