"""FastAPI REST API for CDC pipeline management."""

from __future__ import annotations

import logging
import os
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

try:
    from fastapi import FastAPI, HTTPException, status, Depends, Request
    from fastapi.responses import JSONResponse
    from fastapi.middleware.cors import CORSMiddleware
    from pydantic import BaseModel, Field
    FASTAPI_AVAILABLE = True
except ImportError:
    FASTAPI_AVAILABLE = False
    # Create dummy classes for when FastAPI is not available
    class FastAPI:
        def __init__(self, *args, **kwargs):
            pass
        def post(self, *args, **kwargs):
            return lambda f: f
        def get(self, *args, **kwargs):
            return lambda f: f
        def put(self, *args, **kwargs):
            return lambda f: f
        def delete(self, *args, **kwargs):
            return lambda f: f
    class HTTPException(Exception):
        pass
    class BaseModel:
        pass
    class Field:
        pass

from ingestion.cdc_manager import CDCManager
from ingestion.pipeline_service import PipelineService
from ingestion.connection_service import ConnectionService
from ingestion.discovery_service import DiscoveryService
from ingestion.schema_service import SchemaService
from ingestion.metrics_collector import MetricsCollector
from ingestion.lag_monitor import LagMonitor
from ingestion.data_quality import DataQualityMonitor
from ingestion.alerting.alert_engine import AlertEngine
from ingestion.monitoring import CDCMonitor
from ingestion.recovery import RecoveryManager
from ingestion.models import Connection, Pipeline, PipelineStatus, FullLoadStatus, CDCStatus, PipelineMode
from ingestion.database import get_db
from ingestion.database.models_db import ConnectionModel, PipelineModel, UserModel
from sqlalchemy.orm import Session
import hashlib
import secrets
import os

# Try to import JWT library
try:
    from jose import jwt
    JWT_AVAILABLE = True
except ImportError:
    try:
        import jwt
        JWT_AVAILABLE = True
    except ImportError:
        JWT_AVAILABLE = False

logger = logging.getLogger(__name__)

# Initialize FastAPI app
app = FastAPI(title="CDC Pipeline API", version="1.0.0")

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://localhost:3001"],  # Next.js default ports
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize services
cdc_manager = CDCManager()
pipeline_service = PipelineService(cdc_manager)
connection_service = ConnectionService()
discovery_service = DiscoveryService()
schema_service = SchemaService()
cdc_monitor = CDCMonitor(cdc_manager.kafka_client)

# Monitoring services (will use db session from dependency injection)
lag_monitor = LagMonitor(connection_service)
data_quality_monitor = DataQualityMonitor(connection_service)
recovery_manager = RecoveryManager(cdc_manager)


# Pydantic models for request/response
class ConnectionCreate(BaseModel):
    """Connection creation request model."""
    name: str
    connection_type: str = Field(default="source", description="'source' or 'target' - optional, defaults to 'source'. Role is determined when creating pipelines.")
    database_type: str = Field(..., description="'postgresql' or 'sqlserver'")
    host: str
    port: int
    database: str
    username: str
    password: str
    schema: Optional[str] = None
    additional_config: Optional[Dict[str, Any]] = None


class PipelineCreate(BaseModel):
    """Pipeline creation request model."""
    name: str
    source_connection_id: str
    target_connection_id: str
    source_database: str
    source_schema: str
    source_tables: List[str]
    target_database: Optional[str] = None
    target_schema: Optional[str] = None
    target_tables: Optional[List[str]] = None
    mode: str = PipelineMode.FULL_LOAD_AND_CDC.value
    enable_full_load: Optional[bool] = None  # Deprecated, use mode instead
    auto_create_target: bool = True
    target_table_mapping: Optional[Dict[str, str]] = None
    table_filter: Optional[str] = None


# API Endpoints

@app.get("/")
async def root():
    """Root endpoint."""
    return {"message": "CDC Pipeline API", "version": "1.0.0"}


@app.post("/api/v1/connections", status_code=status.HTTP_201_CREATED)
async def create_connection(
    connection_data: ConnectionCreate,
    db: Session = Depends(get_db)
) -> Dict[str, Any]:
    """Create a new database connection.
    
    Args:
        connection_data: Connection data
        db: Database session
        
    Returns:
        Created connection
    """
    
    try:
        # connection_type is optional - default to "source" if not provided
        # The actual role (source/target) is determined when creating pipelines
        connection_type_value = connection_data.connection_type or "source"
        
        connection_model = ConnectionModel(
            id=str(uuid.uuid4()),
            name=connection_data.name,
            connection_type=connection_type_value,
            database_type=connection_data.database_type,
            host=connection_data.host,
            port=connection_data.port,
            database=connection_data.database,
            username=connection_data.username,
            password=connection_data.password,
            schema=connection_data.schema,
            additional_config=connection_data.additional_config or {}
        )
        
        db.add(connection_model)
        db.commit()
        db.refresh(connection_model)
        
        return {
            "id": connection_model.id,
            "name": connection_model.name,
            "connection_type": connection_model.connection_type.value,
            "database_type": connection_model.database_type.value,
            "host": connection_model.host,
            "port": connection_model.port,
            "database": connection_model.database,
            "username": connection_model.username,
            "password": "***",
            "schema": connection_model.schema,
            "additional_config": connection_model.additional_config,
            "is_active": connection_model.is_active,
            "last_tested_at": connection_model.last_tested_at.isoformat() if connection_model.last_tested_at else None,
            "last_test_status": connection_model.last_test_status,
            "created_at": connection_model.created_at.isoformat(),
            "updated_at": connection_model.updated_at.isoformat()
        }
        
    except Exception as e:
        db.rollback()
        logger.error(f"Failed to create connection: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.get("/api/v1/connections")
async def list_connections(
    db: Session = Depends(get_db),
    active_only: bool = False
) -> List[Dict[str, Any]]:
    """List all connections.
    
    Args:
        db: Database session
        active_only: Only return active connections
        
    Returns:
        List of connections
    """
    
    try:
        query = db.query(ConnectionModel).filter(ConnectionModel.deleted_at.is_(None))
        if active_only:
            query = query.filter(ConnectionModel.is_active == True)
        
        connections = query.all()
        
        return [
            {
                "id": conn.id,
                "name": conn.name,
                "connection_type": conn.connection_type.value,
                "database_type": conn.database_type.value,
                "host": conn.host,
                "port": conn.port,
                "database": conn.database,
                "username": conn.username,
                "password": "***",
                "schema": conn.schema,
                "additional_config": conn.additional_config,
                "is_active": conn.is_active,
                "last_tested_at": conn.last_tested_at.isoformat() if conn.last_tested_at else None,
                "last_test_status": conn.last_test_status,
                "created_at": conn.created_at.isoformat(),
                "updated_at": conn.updated_at.isoformat()
            }
            for conn in connections
        ]
    except Exception as e:
        logger.error(f"Failed to list connections: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.get("/api/v1/connections/{connection_id}")
async def get_connection(
    connection_id: str,
    db: Session = Depends(get_db)
) -> Dict[str, Any]:
    """Get connection by ID.
    
    Args:
        connection_id: Connection ID
        db: Database session
        
    Returns:
        Connection details
    """
    
    try:
        connection = db.query(ConnectionModel).filter(
            ConnectionModel.id == connection_id,
            ConnectionModel.deleted_at.is_(None)
        ).first()
        
        if not connection:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Connection not found: {connection_id}"
            )
        
        return {
            "id": connection.id,
            "name": connection.name,
            "connection_type": connection.connection_type.value,
            "database_type": connection.database_type.value,
            "host": connection.host,
            "port": connection.port,
            "database": connection.database,
            "username": connection.username,
            "password": "***",
            "schema": connection.schema,
            "additional_config": connection.additional_config,
            "is_active": connection.is_active,
            "last_tested_at": connection.last_tested_at.isoformat() if connection.last_tested_at else None,
            "last_test_status": connection.last_test_status,
            "created_at": connection.created_at.isoformat(),
            "updated_at": connection.updated_at.isoformat()
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get connection: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.put("/api/v1/connections/{connection_id}")
async def update_connection(
    connection_id: str,
    connection_data: ConnectionCreate,
    db: Session = Depends(get_db)
) -> Dict[str, Any]:
    """Update a database connection.
    
    Args:
        connection_id: Connection ID
        connection_data: Updated connection data
        db: Database session
        
    Returns:
        Updated connection
    """
    
    try:
        connection = db.query(ConnectionModel).filter(
            ConnectionModel.id == connection_id,
            ConnectionModel.deleted_at.is_(None)
        ).first()
        
        if not connection:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Connection not found: {connection_id}"
            )
        
        # Update fields
        connection.name = connection_data.name
        connection.connection_type = connection_data.connection_type
        connection.database_type = connection_data.database_type
        connection.host = connection_data.host
        connection.port = connection_data.port
        connection.database = connection_data.database
        connection.username = connection_data.username
        connection.password = connection_data.password
        connection.schema = connection_data.schema
        connection.additional_config = connection_data.additional_config or {}
        connection.updated_at = datetime.utcnow()
        
        db.commit()
        db.refresh(connection)
        
        return {
            "id": connection.id,
            "name": connection.name,
            "connection_type": connection.connection_type.value,
            "database_type": connection.database_type.value,
            "host": connection.host,
            "port": connection.port,
            "database": connection.database,
            "username": connection.username,
            "password": "***",
            "schema": connection.schema,
            "additional_config": connection.additional_config,
            "is_active": connection.is_active,
            "last_tested_at": connection.last_tested_at.isoformat() if connection.last_tested_at else None,
            "last_test_status": connection.last_test_status,
            "created_at": connection.created_at.isoformat(),
            "updated_at": connection.updated_at.isoformat()
        }
        
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Failed to update connection: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )
    finally:
        if db:
            db.close()


@app.delete("/api/v1/connections/{connection_id}")
async def delete_connection(
    connection_id: str,
    db: Session = Depends(get_db),
    hard_delete: bool = False
) -> Dict[str, Any]:
    """Delete a database connection.
    
    Args:
        connection_id: Connection ID
        db: Database session
        hard_delete: If True, permanently delete. If False, soft delete.
        
    Returns:
        Deletion result
    """
    
    try:
        connection = db.query(ConnectionModel).filter(
            ConnectionModel.id == connection_id,
            ConnectionModel.deleted_at.is_(None)
        ).first()
        
        if not connection:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Connection not found: {connection_id}"
            )
        
        # Check if connection is used by any pipelines
        pipelines_using = db.query(PipelineModel).filter(
            (PipelineModel.source_connection_id == connection_id) |
            (PipelineModel.target_connection_id == connection_id)
        ).count()
        
        if pipelines_using > 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot delete connection: {pipelines_using} pipeline(s) are using this connection"
            )
        
        if hard_delete:
            db.delete(connection)
        else:
            connection.deleted_at = datetime.utcnow()
            connection.is_active = False
        
        db.commit()
        
        return {
            "message": f"Connection {connection_id} deleted",
            "hard_delete": hard_delete
        }
        
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Failed to delete connection: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )
    finally:
        if db:
            db.close()


@app.post("/api/v1/connections/test")
async def test_connection_data(connection_data: ConnectionCreate) -> Dict[str, Any]:
    """Test a database connection before creating it.
    
    Args:
        connection_data: Connection data to test
        
    Returns:
        Test result
    """
    try:
        # Create a temporary connection model for testing
        from ingestion.models import Connection
        from ingestion.database.models_db import ConnectionType, DatabaseType
        
        # Convert ConnectionCreate to Connection model
        # Connection class expects strings, not enums
        temp_connection = Connection(
            id=str(uuid.uuid4()),
            name="temp_test",
            connection_type=connection_data.connection_type or "source",  # String, not enum
            database_type=connection_data.database_type,  # String, not enum
            host=connection_data.host,
            port=connection_data.port,
            database=connection_data.database,
            username=connection_data.username,
            password=connection_data.password,
            schema=connection_data.schema,
            additional_config=connection_data.additional_config or {}
        )
        
        # Test the connection directly
        result = connection_service.test_connection_data(temp_connection)
        return result
    except Exception as e:
        logger.error(f"Failed to test connection: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.post("/api/v1/connections/{connection_id}/test")
async def test_connection(connection_id: str) -> Dict[str, Any]:
    """Test an existing database connection.
    
    Args:
        connection_id: Connection ID
        
    Returns:
        Test result
    """
    try:
        result = connection_service.test_connection(connection_id, save_history=True)
        return result
    except Exception as e:
        logger.error(f"Failed to test connection: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.get("/api/v1/connections/{connection_id}/test/history")
async def get_connection_test_history(
    connection_id: str,
    limit: int = 10
) -> List[Dict[str, Any]]:
    """Get connection test history.
    
    Args:
        connection_id: Connection ID
        limit: Maximum number of records to return
        
    Returns:
        List of test history records
    """
    try:
        history = connection_service.get_test_history(connection_id, limit=limit)
        return history
    except Exception as e:
        logger.error(f"Failed to get test history: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.get("/api/v1/connections/{connection_id}/databases")
async def list_connection_databases(connection_id: str) -> Dict[str, Any]:
    """List databases available in a connection.
    
    Args:
        connection_id: Connection ID
        
    Returns:
        Dictionary with list of databases
    """
    try:
        result = connection_service.discover_databases(connection_id)
        if not result.get("success"):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=result.get("error", "Failed to discover databases")
            )
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to list databases: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.get("/api/v1/connections/{connection_id}/schemas")
async def list_connection_schemas(
    connection_id: str,
    database: Optional[str] = None
) -> Dict[str, Any]:
    """List schemas in a database.
    
    Args:
        connection_id: Connection ID
        database: Database name (optional, uses connection default)
        
    Returns:
        Dictionary with list of schemas
    """
    try:
        result = connection_service.discover_schemas(connection_id, database=database)
        if not result.get("success"):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=result.get("error", "Failed to discover schemas")
            )
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to list schemas: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.get("/api/v1/connections/{connection_id}/tables")
async def list_connection_tables(
    connection_id: str,
    database: Optional[str] = None,
    schema: Optional[str] = None
) -> Dict[str, Any]:
    """List tables in a schema.
    
    Args:
        connection_id: Connection ID
        database: Database name (optional)
        schema: Schema name (optional)
        
    Returns:
        Dictionary with list of tables
    """
    try:
        result = connection_service.discover_tables(
            connection_id,
            database=database,
            schema=schema
        )
        if not result.get("success"):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=result.get("error", "Failed to discover tables")
            )
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to list tables: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.get("/api/v1/connections/{connection_id}/table/{table_name}/schema")
async def get_table_schema(
    connection_id: str,
    table_name: str,
    database: Optional[str] = None,
    schema: Optional[str] = None
) -> Dict[str, Any]:
    """Get detailed schema information for a table.
    
    Args:
        connection_id: Connection ID
        table_name: Table name
        database: Database name (optional)
        schema: Schema name (optional)
        
    Returns:
        Dictionary with table schema details
    """
    try:
        result = connection_service.get_table_schema(
            connection_id,
            table_name,
            database=database,
            schema=schema
        )
        if not result.get("success"):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=result.get("error", "Failed to get table schema")
            )
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get table schema: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.get("/api/v1/connections/{connection_id}/discover")
async def discover_connection(
    connection_id: str,
    database: Optional[str] = None,
    schema: Optional[str] = None
) -> Dict[str, Any]:
    """Full discovery of databases, schemas, and tables.
    
    Args:
        connection_id: Connection ID
        database: Database name (optional, for schema/table discovery)
        schema: Schema name (optional, for table discovery)
        
    Returns:
        Dictionary with discovery results
    """
    try:
        result = {
            "connection_id": connection_id,
            "databases": None,
            "schemas": None,
            "tables": None
        }
        
        # Discover databases
        db_result = connection_service.discover_databases(connection_id)
        if db_result.get("success"):
            result["databases"] = db_result.get("databases", [])
        
        # Discover schemas if database specified
        if database:
            schema_result = connection_service.discover_schemas(connection_id, database=database)
            if schema_result.get("success"):
                result["schemas"] = schema_result.get("schemas", [])
            
            # Discover tables if schema specified
            if schema:
                table_result = connection_service.discover_tables(
                    connection_id,
                    database=database,
                    schema=schema
                )
                if table_result.get("success"):
                    result["tables"] = table_result.get("tables", [])
        
        return result
        
    except Exception as e:
        logger.error(f"Failed to discover connection: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.post("/api/pipelines", status_code=status.HTTP_201_CREATED)
async def create_pipeline(pipeline_data: PipelineCreate) -> Dict[str, Any]:
    """Create a new CDC pipeline.
    
    Args:
        pipeline_data: Pipeline data
        
    Returns:
        Created pipeline
    """
    try:
        source_connection = cdc_manager.get_connection(pipeline_data.source_connection_id)
        target_connection = cdc_manager.get_connection(pipeline_data.target_connection_id)
        
        if not source_connection:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Source connection not found: {pipeline_data.source_connection_id}"
            )
        
        if not target_connection:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Target connection not found: {pipeline_data.target_connection_id}"
            )
        
        # Determine mode - handle backward compatibility
        mode = pipeline_data.mode
        if pipeline_data.enable_full_load is not None:
            # Backward compatibility: convert enable_full_load to mode
            if pipeline_data.enable_full_load:
                mode = PipelineMode.FULL_LOAD_AND_CDC.value if mode == PipelineMode.CDC_ONLY.value else mode
            else:
                mode = PipelineMode.CDC_ONLY.value
        
        pipeline = Pipeline(
            id=str(uuid.uuid4()),
            name=pipeline_data.name,
            source_connection_id=pipeline_data.source_connection_id,
            target_connection_id=pipeline_data.target_connection_id,
            source_database=pipeline_data.source_database,
            source_schema=pipeline_data.source_schema,
            source_tables=pipeline_data.source_tables,
            target_database=pipeline_data.target_database,
            target_schema=pipeline_data.target_schema,
            target_tables=pipeline_data.target_tables,
            mode=mode,
            enable_full_load=pipeline_data.enable_full_load,
            auto_create_target=pipeline_data.auto_create_target,
            target_table_mapping=pipeline_data.target_table_mapping,
            table_filter=pipeline_data.table_filter
        )
        
        created_pipeline = pipeline_service.create_pipeline(
            pipeline=pipeline,
            source_connection=source_connection,
            target_connection=target_connection
        )
        
        return created_pipeline.to_dict()
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to create pipeline: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.get("/api/pipelines")
async def list_pipelines() -> List[Dict[str, Any]]:
    """List all pipelines.
    
    Returns:
        List of pipelines
    """
    return pipeline_service.list_pipelines()


@app.get("/api/pipelines/{pipeline_id}")
async def get_pipeline(pipeline_id: str) -> Dict[str, Any]:
    """Get pipeline by ID.
    
    Args:
        pipeline_id: Pipeline ID
        
    Returns:
        Pipeline details
    """
    status_info = pipeline_service.get_pipeline_status(pipeline_id)
    return status_info


@app.post("/api/pipelines/{pipeline_id}/start")
async def start_pipeline(pipeline_id: str) -> Dict[str, Any]:
    """Start a pipeline.
    
    Args:
        pipeline_id: Pipeline ID
        
    Returns:
        Startup result
    """
    try:
        result = pipeline_service.start_pipeline(pipeline_id)
        return result
    except Exception as e:
        logger.error(f"Failed to start pipeline: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.post("/api/pipelines/{pipeline_id}/stop")
async def stop_pipeline(pipeline_id: str) -> Dict[str, Any]:
    """Stop a pipeline.
    
    Args:
        pipeline_id: Pipeline ID
        
    Returns:
        Stop result
    """
    try:
        result = pipeline_service.stop_pipeline(pipeline_id)
        return result
    except Exception as e:
        logger.error(f"Failed to stop pipeline: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.get("/api/pipelines/{pipeline_id}/tables/preview")
async def preview_table_mappings(pipeline_id: str) -> Dict[str, Any]:
    """Preview table mappings for a pipeline.
    
    Args:
        pipeline_id: Pipeline ID
        
    Returns:
        Dictionary with table mapping preview
    """
    try:
        pipeline = cdc_manager.pipeline_store.get(pipeline_id)
        if not pipeline:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Pipeline not found: {pipeline_id}"
            )
        
        # Generate table mappings
        mappings = {}
        source_tables = pipeline.source_tables
        target_tables = pipeline.target_tables or source_tables.copy()
        
        # Apply custom mapping if provided
        if pipeline.target_table_mapping:
            for source_table in source_tables:
                target_table = pipeline.target_table_mapping.get(source_table, source_table)
                mappings[source_table] = {
                    "source": f"{pipeline.source_database}.{pipeline.source_schema}.{source_table}",
                    "target": f"{pipeline.target_database or 'default'}.{pipeline.target_schema or 'default'}.{target_table}",
                    "mapped_name": target_table
                }
        else:
            # Use 1:1 mapping
            for i, source_table in enumerate(source_tables):
                target_table = target_tables[i] if i < len(target_tables) else source_table
                mappings[source_table] = {
                    "source": f"{pipeline.source_database}.{pipeline.source_schema}.{source_table}",
                    "target": f"{pipeline.target_database or 'default'}.{pipeline.target_schema or 'default'}.{target_table}",
                    "mapped_name": target_table
                }
        
        return {
            "pipeline_id": pipeline_id,
            "mappings": mappings,
            "auto_create_target": pipeline.auto_create_target,
            "table_count": len(mappings)
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to preview table mappings: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.post("/api/pipelines/{pipeline_id}/validate")
async def validate_pipeline(pipeline_id: str) -> Dict[str, Any]:
    """Validate pipeline configuration.
    
    Args:
        pipeline_id: Pipeline ID
        
    Returns:
        Validation result
    """
    try:
        pipeline = cdc_manager.pipeline_store.get(pipeline_id)
        if not pipeline:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Pipeline not found: {pipeline_id}"
            )
        
        validation_errors = []
        validation_warnings = []
        
        # Validate connections exist
        source_conn = cdc_manager.get_connection(pipeline.source_connection_id)
        target_conn = cdc_manager.get_connection(pipeline.target_connection_id)
        
        if not source_conn:
            validation_errors.append(f"Source connection not found: {pipeline.source_connection_id}")
        if not target_conn:
            validation_errors.append(f"Target connection not found: {pipeline.target_connection_id}")
        
        # Validate tables are specified
        if not pipeline.source_tables:
            validation_errors.append("No source tables specified")
        
        # Validate mode
        mode = pipeline.mode
        if isinstance(mode, str):
            try:
                mode = PipelineMode(mode)
            except ValueError:
                validation_errors.append(f"Invalid pipeline mode: {mode}")
        
        # Validate table mappings
        if pipeline.target_table_mapping:
            for source_table in pipeline.source_tables:
                if source_table not in pipeline.target_table_mapping:
                    validation_warnings.append(f"No mapping specified for table: {source_table}")
        
        # Validate connections are testable
        if source_conn:
            is_valid, error = connection_service.validate_connection(pipeline.source_connection_id)
            if not is_valid:
                validation_warnings.append(f"Source connection test failed: {error}")
        
        if target_conn:
            is_valid, error = connection_service.validate_connection(pipeline.target_connection_id)
            if not is_valid:
                validation_warnings.append(f"Target connection test failed: {error}")
        
        return {
            "pipeline_id": pipeline_id,
            "valid": len(validation_errors) == 0,
            "errors": validation_errors,
            "warnings": validation_warnings
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to validate pipeline: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.post("/api/pipelines/{pipeline_id}/tables/select")
async def select_pipeline_tables(
    pipeline_id: str,
    tables: List[str]
) -> Dict[str, Any]:
    """Select tables for a pipeline.
    
    Args:
        pipeline_id: Pipeline ID
        tables: List of table names to select
        
    Returns:
        Updated pipeline with selected tables
    """
    try:
        pipeline = cdc_manager.pipeline_store.get(pipeline_id)
        if not pipeline:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Pipeline not found: {pipeline_id}"
            )
        
        # Validate table selection
        validation = discovery_service.validate_table_selection(
            pipeline.source_connection_id,
            tables,
            database=pipeline.source_database,
            schema=pipeline.source_schema
        )
        
        if not validation.get("valid"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Table selection validation failed: {validation.get('errors')}"
            )
        
        # Update pipeline with selected tables
        pipeline.source_tables = tables
        
        # Generate table mappings
        mapping = discovery_service.map_tables(
            source_tables=tables,
            target_tables=pipeline.target_tables,
            custom_mapping=pipeline.target_table_mapping
        )
        pipeline.target_table_mapping = mapping
        
        return {
            "pipeline_id": pipeline_id,
            "selected_tables": tables,
            "table_mapping": mapping,
            "validation": validation
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to select tables: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.get("/api/pipelines/{pipeline_id}/tables/mapping")
async def get_table_mapping(pipeline_id: str) -> Dict[str, Any]:
    """Get current table mappings for a pipeline.
    
    Args:
        pipeline_id: Pipeline ID
        
    Returns:
        Dictionary with table mappings
    """
    try:
        pipeline = cdc_manager.pipeline_store.get(pipeline_id)
        if not pipeline:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Pipeline not found: {pipeline_id}"
            )
        
        # Generate or return existing mapping
        if pipeline.target_table_mapping:
            mapping = pipeline.target_table_mapping
        else:
            mapping = discovery_service.map_tables(
                source_tables=pipeline.source_tables,
                target_tables=pipeline.target_tables
            )
        
        return {
            "pipeline_id": pipeline_id,
            "source_tables": pipeline.source_tables,
            "target_tables": pipeline.target_tables,
            "mapping": mapping
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get table mapping: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.get("/api/v1/connections/{connection_id}/tables/{table_name}/dependencies")
async def get_table_dependencies(
    connection_id: str,
    table_name: str,
    database: Optional[str] = None,
    schema: Optional[str] = None
) -> Dict[str, Any]:
    """Get foreign key dependencies for a table.
    
    Args:
        connection_id: Connection ID
        table_name: Table name
        database: Database name (optional)
        schema: Schema name (optional)
        
    Returns:
        Dictionary with dependency information
    """
    try:
        result = discovery_service.get_table_dependencies(
            connection_id,
            table_name,
            database=database,
            schema=schema
        )
        if not result.get("success"):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=result.get("error", "Failed to get dependencies")
            )
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get table dependencies: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.get("/api/v1/connections/{connection_id}/tables/size-estimate")
async def estimate_tables_size(
    connection_id: str,
    tables: List[str],
    database: Optional[str] = None,
    schema: Optional[str] = None
) -> Dict[str, Any]:
    """Estimate data size for tables.
    
    Args:
        connection_id: Connection ID
        tables: List of table names (query parameter)
        database: Database name (optional)
        schema: Schema name (optional)
        
    Returns:
        Dictionary with size estimates
    """
    try:
        result = discovery_service.estimate_data_size(
            connection_id,
            tables,
            database=database,
            schema=schema
        )
        return result
    except Exception as e:
        logger.error(f"Failed to estimate table size: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.post("/api/pipelines/{pipeline_id}/schema/create")
async def create_pipeline_schema(pipeline_id: str) -> Dict[str, Any]:
    """Manually create target schema and tables for a pipeline.
    
    Args:
        pipeline_id: Pipeline ID
        
    Returns:
        Schema creation result
    """
    try:
        pipeline = cdc_manager.pipeline_store.get(pipeline_id)
        if not pipeline:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Pipeline not found: {pipeline_id}"
            )
        
        source_connection = cdc_manager.get_connection(pipeline.source_connection_id)
        target_connection = cdc_manager.get_connection(pipeline.target_connection_id)
        
        if not source_connection or not target_connection:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Source or target connection not found"
            )
        
        target_schema = pipeline.target_schema or target_connection.schema or ("public" if target_connection.database_type == "postgresql" else "dbo")
        target_database = pipeline.target_database or target_connection.database
        
        results = {
            "pipeline_id": pipeline_id,
            "schema_result": None,
            "tables": []
        }
        
        # Create schema
        schema_result = schema_service.create_target_schema(
            connection_id=target_connection.id,
            schema_name=target_schema,
            database=target_database
        )
        results["schema_result"] = schema_result
        
        # Create tables
        for source_table in pipeline.source_tables:
            target_table = pipeline.target_table_mapping.get(source_table, source_table) if pipeline.target_table_mapping else source_table
            
            table_result = schema_service.create_target_table(
                source_connection_id=source_connection.id,
                target_connection_id=target_connection.id,
                table_name=source_table,
                source_database=pipeline.source_database,
                source_schema=pipeline.source_schema,
                target_database=target_database,
                target_schema=target_schema,
                target_table_name=target_table
            )
            results["tables"].append({
                "source_table": source_table,
                "target_table": target_table,
                "result": table_result
            })
        
        return results
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to create pipeline schema: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.get("/api/pipelines/{pipeline_id}/schema/diff")
async def get_pipeline_schema_diff(pipeline_id: str) -> Dict[str, Any]:
    """Show schema differences between source and target.
    
    Args:
        pipeline_id: Pipeline ID
        
    Returns:
        Schema diff result
    """
    try:
        pipeline = cdc_manager.pipeline_store.get(pipeline_id)
        if not pipeline:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Pipeline not found: {pipeline_id}"
            )
        
        source_connection = cdc_manager.get_connection(pipeline.source_connection_id)
        target_connection = cdc_manager.get_connection(pipeline.target_connection_id)
        
        if not source_connection or not target_connection:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Source or target connection not found"
            )
        
        target_schema = pipeline.target_schema or target_connection.schema or ("public" if target_connection.database_type == "postgresql" else "dbo")
        target_database = pipeline.target_database or target_connection.database
        
        results = {
            "pipeline_id": pipeline_id,
            "tables": []
        }
        
        # Compare schemas for each table
        for source_table in pipeline.source_tables:
            target_table = pipeline.target_table_mapping.get(source_table, source_table) if pipeline.target_table_mapping else source_table
            
            sync_result = schema_service.sync_schema(
                source_connection_id=source_connection.id,
                target_connection_id=target_connection.id,
                table_name=source_table,
                source_database=pipeline.source_database,
                source_schema=pipeline.source_schema,
                target_database=target_database,
                target_schema=target_schema,
                target_table_name=target_table
            )
            
            results["tables"].append({
                "source_table": source_table,
                "target_table": target_table,
                "sync_result": sync_result
            })
        
        return results
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get schema diff: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.get("/api/pipelines/{pipeline_id}/status")
async def get_pipeline_status(pipeline_id: str) -> Dict[str, Any]:
    """Get pipeline status.
    
    Args:
        pipeline_id: Pipeline ID
        
    Returns:
        Pipeline status
    """
    try:
        return pipeline_service.get_pipeline_status(pipeline_id)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.delete("/api/pipelines/{pipeline_id}")
async def delete_pipeline(pipeline_id: str) -> Dict[str, Any]:
    """Delete a pipeline.
    
    Args:
        pipeline_id: Pipeline ID
        
    Returns:
        Deletion result
    """
    try:
        # Stop pipeline first
        try:
            pipeline_service.stop_pipeline(pipeline_id)
        except Exception:
            pass  # Ignore if already stopped
        
        # Remove from store
        if pipeline_id in cdc_manager.pipeline_store:
            del cdc_manager.pipeline_store[pipeline_id]
        
        return {"message": f"Pipeline {pipeline_id} deleted"}
    except Exception as e:
        logger.error(f"Failed to delete pipeline: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.get("/api/connectors")
async def list_connectors() -> List[str]:
    """List all Kafka Connect connectors.
    
    Returns:
        List of connector names
    """
    try:
        return cdc_manager.kafka_client.list_connectors()
    except Exception as e:
        logger.error(f"Failed to list connectors: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.get("/api/connectors/{connector_name}/status")
async def get_connector_status(connector_name: str) -> Dict[str, Any]:
    """Get connector status.
    
    Args:
        connector_name: Connector name
        
    Returns:
        Connector status
    """
    try:
        return cdc_manager.kafka_client.get_connector_status(connector_name)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.post("/api/connectors/{connector_name}/restart")
async def restart_connector(connector_name: str) -> Dict[str, Any]:
    """Restart a connector.
    
    Args:
        connector_name: Connector name
        
    Returns:
        Restart result
    """
    try:
        cdc_manager.kafka_client.restart_connector(connector_name)
        return {"message": f"Connector {connector_name} restarted"}
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


# ==================== Monitoring & Metrics Endpoints ====================

@app.get("/api/monitoring/dashboard")
async def get_monitoring_dashboard(db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Get overall monitoring dashboard data."""
    try:
        pipelines = db.query(PipelineModel).filter(PipelineModel.deleted_at.is_(None)).all()
        total_pipelines = len(pipelines)
        active_pipelines = len([p for p in pipelines if p.status == PipelineStatus.RUNNING])
        stopped_pipelines = len([p for p in pipelines if p.status == PipelineStatus.STOPPED])
        error_pipelines = len([p for p in pipelines if p.status == PipelineStatus.ERROR])
        from ingestion.database.models_db import PipelineMetricsModel
        from sqlalchemy import desc
        recent_metrics = db.query(PipelineMetricsModel).order_by(desc(PipelineMetricsModel.timestamp)).limit(10).all()
        return {
            "total_pipelines": total_pipelines,
            "active_pipelines": active_pipelines,
            "stopped_pipelines": stopped_pipelines,
            "error_pipelines": error_pipelines,
            "recent_metrics": [{"pipeline_id": m.pipeline_id, "timestamp": m.timestamp.isoformat(), "lag_seconds": m.lag_seconds, "error_count": m.error_count} for m in recent_metrics],
            "timestamp": datetime.utcnow().isoformat()
        }
    except Exception as e:
        logger.error(f"Failed to get monitoring dashboard: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@app.get("/api/monitoring/pipelines/{pipeline_id}/metrics")
async def get_pipeline_metrics(pipeline_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Get pipeline-specific metrics."""
    try:
        pipeline = cdc_manager.pipeline_store.get(pipeline_id)
        if not pipeline:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Pipeline not found: {pipeline_id}")
        metrics_collector = MetricsCollector(cdc_manager.kafka_client, db)
        return metrics_collector.collect_pipeline_metrics(pipeline)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get pipeline metrics: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@app.get("/api/monitoring/pipelines/{pipeline_id}/lag")
async def get_pipeline_lag(pipeline_id: str) -> Dict[str, Any]:
    """Get replication lag for a pipeline."""
    try:
        pipeline = cdc_manager.pipeline_store.get(pipeline_id)
        if not pipeline:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Pipeline not found: {pipeline_id}")
        return lag_monitor.calculate_lag(pipeline.source_connection_id, pipeline.target_connection_id, pipeline.source_database)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get pipeline lag: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@app.get("/api/monitoring/pipelines/{pipeline_id}/health")
async def get_pipeline_health(pipeline_id: str) -> Dict[str, Any]:
    """Get pipeline health check."""
    try:
        pipeline = cdc_manager.pipeline_store.get(pipeline_id)
        if not pipeline:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Pipeline not found: {pipeline_id}")
        return cdc_monitor.check_pipeline_health(pipeline)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get pipeline health: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@app.get("/api/monitoring/health")
async def get_system_health() -> Dict[str, Any]:
    """Get overall system health."""
    try:
        kafka_healthy = False
        try:
            cdc_manager.kafka_client.list_connectors()
            kafka_healthy = True
        except Exception:
            pass
        return {"status": "healthy" if kafka_healthy else "degraded", "components": {"kafka_connect": "healthy" if kafka_healthy else "unhealthy", "database": "healthy"}, "timestamp": datetime.utcnow().isoformat()}
    except Exception as e:
        logger.error(f"Failed to get system health: {e}", exc_info=True)
        return {"status": "error", "error": str(e), "timestamp": datetime.utcnow().isoformat()}


@app.post("/api/pipelines/{pipeline_id}/recover")
async def recover_pipeline(pipeline_id: str) -> Dict[str, Any]:
    """Recover a failed pipeline."""
    try:
        result = recovery_manager.recover_failed_pipeline(pipeline_id)
        if not result.get("success"):
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=result.get("error", "Recovery failed"))
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to recover pipeline: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


# User management endpoints
class UserCreate(BaseModel):
    """User creation request model."""
    email: str
    full_name: str
    password: str
    role_name: str = "user"  # 'user', 'operator', 'viewer', 'admin'


class UserResponse(BaseModel):
    """User response model."""
    id: str
    email: str
    full_name: str
    role_name: str
    is_active: bool
    is_superuser: bool
    created_at: str
    updated_at: Optional[str] = None


def hash_password(password: str) -> str:
    """Hash a password using SHA256 (simple hashing for now)."""
    # In production, use bcrypt or argon2
    salt = secrets.token_hex(16)
    return hashlib.sha256((password + salt).encode()).hexdigest() + ":" + salt


def verify_password(password: str, hashed: str) -> bool:
    """Verify a password against a hash."""
    try:
        hash_part, salt = hashed.split(":")
        return hashlib.sha256((password + salt).encode()).hexdigest() == hash_part
    except:
        return False


@app.post("/api/v1/users/", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def create_user(user_data: UserCreate, db: Session = Depends(get_db)):
    """Create a new user."""
    try:
        # Log the incoming request for debugging
        logger.info(f"Creating user with email: {user_data.email}, role: {user_data.role_name}")
        
        # Validate email format (basic check)
        if not user_data.email or "@" not in user_data.email:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid email format"
            )
        
        # Validate password length
        if not user_data.password or len(user_data.password) < 8:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Password must be at least 8 characters long"
            )
        
        # Validate full_name
        if not user_data.full_name or len(user_data.full_name.strip()) == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Full name is required"
            )
        
        # Check if user already exists
        existing_user = db.query(UserModel).filter(UserModel.email == user_data.email.lower().strip()).first()
        if existing_user:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="User with this email already exists"
            )
        
        # Validate role
        valid_roles = ["user", "operator", "viewer", "admin"]
        if user_data.role_name not in valid_roles:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid role. Must be one of: {', '.join(valid_roles)}"
            )
        
        # Create user (normalize email to lowercase)
        hashed_password = hash_password(user_data.password)
        is_superuser = user_data.role_name == "admin"
        
        new_user = UserModel(
            id=str(uuid.uuid4()),
            email=user_data.email.lower().strip(),
            full_name=user_data.full_name.strip(),
            hashed_password=hashed_password,
            role_name=user_data.role_name,
            is_superuser=is_superuser,
            is_active=True
        )
        
        db.add(new_user)
        db.commit()
        db.refresh(new_user)
        
        return UserResponse(
            id=new_user.id,
            email=new_user.email,
            full_name=new_user.full_name,
            role_name=new_user.role_name,
            is_active=new_user.is_active,
            is_superuser=new_user.is_superuser,
            created_at=new_user.created_at.isoformat(),
            updated_at=new_user.updated_at.isoformat() if new_user.updated_at else None
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating user: {e}", exc_info=True)
        db.rollback()
        # Return more detailed error message
        error_detail = str(e)
        if "UNIQUE constraint" in error_detail or "duplicate key" in error_detail.lower():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="User with this email already exists"
            )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to create user: {error_detail}"
        )


@app.get("/api/v1/users/", response_model=List[UserResponse])
def list_users(skip: int = 0, limit: int = 100, db: Session = Depends(get_db)):
    """List all users."""
    try:
        users = db.query(UserModel).offset(skip).limit(limit).all()
        return [
            UserResponse(
                id=user.id,
                email=user.email,
                full_name=user.full_name,
                role_name=user.role_name,
                is_active=user.is_active,
                is_superuser=user.is_superuser,
                created_at=user.created_at.isoformat(),
                updated_at=user.updated_at.isoformat() if user.updated_at else None
            )
            for user in users
        ]
    except Exception as e:
        logger.error(f"Error listing users: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to list users: {str(e)}"
        )


@app.get("/api/v1/users/{user_id}", response_model=UserResponse)
def get_user(user_id: str, db: Session = Depends(get_db)):
    """Get a user by ID."""
    try:
        user = db.query(UserModel).filter(UserModel.id == user_id).first()
        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found"
            )
        
        return UserResponse(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            role_name=user.role_name,
            is_active=user.is_active,
            is_superuser=user.is_superuser,
            created_at=user.created_at.isoformat(),
            updated_at=user.updated_at.isoformat() if user.updated_at else None
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting user: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get user: {str(e)}"
        )


@app.put("/api/v1/users/{user_id}", response_model=UserResponse)
def update_user(user_id: str, user_data: Dict[str, Any], db: Session = Depends(get_db)):
    """Update a user."""
    try:
        user = db.query(UserModel).filter(UserModel.id == user_id).first()
        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found"
            )
        
        # Update fields
        if "full_name" in user_data:
            user.full_name = user_data["full_name"]
        if "role_name" in user_data:
            valid_roles = ["user", "operator", "viewer", "admin"]
            if user_data["role_name"] not in valid_roles:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid role. Must be one of: {', '.join(valid_roles)}"
                )
            user.role_name = user_data["role_name"]
            user.is_superuser = user_data["role_name"] == "admin"
        if "is_active" in user_data:
            user.is_active = user_data["is_active"]
        if "password" in user_data:
            user.hashed_password = hash_password(user_data["password"])
        
        user.updated_at = datetime.utcnow()
        db.commit()
        db.refresh(user)
        
        return UserResponse(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            role_name=user.role_name,
            is_active=user.is_active,
            is_superuser=user.is_superuser,
            created_at=user.created_at.isoformat(),
            updated_at=user.updated_at.isoformat() if user.updated_at else None
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating user: {e}", exc_info=True)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update user: {str(e)}"
        )


@app.delete("/api/v1/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(user_id: str, db: Session = Depends(get_db)):
    """Delete a user."""
    try:
        user = db.query(UserModel).filter(UserModel.id == user_id).first()
        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found"
            )
        
        db.delete(user)
        db.commit()
        return None
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting user: {e}", exc_info=True)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to delete user: {str(e)}"
        )


# Authentication endpoints
class LoginRequest(BaseModel):
    """Login request model."""
    email: str
    password: str


class LoginResponse(BaseModel):
    """Login response model."""
    access_token: str
    token_type: str = "bearer"
    user: UserResponse


@app.post("/api/v1/auth/login", response_model=LoginResponse)
async def login(login_data: LoginRequest, db: Session = Depends(get_db)):
    """Authenticate user and return JWT token."""
    try:
        # Find user by email
        user = db.query(UserModel).filter(UserModel.email == login_data.email).first()
        if not user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password"
            )
        
        # Check if user is active
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User account is inactive"
            )
        
        # Verify password
        if not verify_password(login_data.password, user.hashed_password):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password"
            )
        
        # Generate JWT token
        if not JWT_AVAILABLE:
            # Fallback: simple token (just user ID + email encoded)
            import base64
            token_data = f"{user.id}:{user.email}:{datetime.utcnow().isoformat()}"
            token = base64.b64encode(token_data.encode()).decode()
        else:
            # Use JWT library (python-jose or PyJWT)
            token_data = {
                "sub": user.id,
                "email": user.email,
                "role": user.role_name,
                "exp": datetime.utcnow() + timedelta(days=7)  # 7 day expiry
            }
            # Use secret key from environment or default (CHANGE IN PRODUCTION)
            secret_key = os.getenv("JWT_SECRET_KEY", "secret-key-change-in-production")
            # jwt is already imported (either from jose or PyJWT)
            token = jwt.encode(token_data, secret_key, algorithm="HS256")
        
        return LoginResponse(
            access_token=token,
            token_type="bearer",
            user=UserResponse(
                id=user.id,
                email=user.email,
                full_name=user.full_name,
                role_name=user.role_name,
                is_active=user.is_active,
                is_superuser=user.is_superuser,
                created_at=user.created_at.isoformat(),
                updated_at=user.updated_at.isoformat() if user.updated_at else None
            )
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error during login: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Login failed: {str(e)}"
        )


@app.post("/api/v1/auth/logout")
async def logout():
    """Logout endpoint (client-side token removal)."""
    return {"message": "Logged out successfully"}


@app.get("/api/v1/auth/me", response_model=UserResponse)
async def get_current_user(
    request: Request,
    db: Session = Depends(get_db)
):
    """Get current authenticated user."""
    try:
        # Get authorization header from request
        auth_header = request.headers.get("authorization") or request.headers.get("Authorization")
        
        # If no token provided, return 401
        if not auth_header or not auth_header.startswith("Bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required. Please provide a valid token."
            )
        
        # Extract token
        token = auth_header.replace("Bearer ", "").strip()
        
        # Verify and decode JWT token
        if not JWT_AVAILABLE:
            # Fallback: decode base64 token
            import base64
            try:
                token_data = base64.b64decode(token).decode()
                user_id = token_data.split(":")[0]
            except:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid token"
                )
        else:
            # Decode JWT token
            secret_key = os.getenv("JWT_SECRET_KEY", "secret-key-change-in-production")
            try:
                token_data = jwt.decode(token, secret_key, algorithms=["HS256"])
                user_id = token_data.get("sub")
            except jwt.ExpiredSignatureError:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Token expired"
                )
            except jwt.InvalidTokenError:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid token"
                )
        
        # Get user from database
        user = db.query(UserModel).filter(UserModel.id == user_id).first()
        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found"
            )
        
        return UserResponse(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            role_name=user.role_name,
            is_active=user.is_active,
            is_superuser=user.is_superuser,
            created_at=user.created_at.isoformat(),
            updated_at=user.updated_at.isoformat() if user.updated_at else None
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting current user: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get user: {str(e)}"
        )


@app.post("/api/v1/auth/forgot-password")
async def forgot_password(email: str, db: Session = Depends(get_db)):
    """Request password reset."""
    # For now, just return success (implement email sending later)
    user = db.query(UserModel).filter(UserModel.email == email).first()
    if not user:
        # Don't reveal if user exists
        return {"message": "If the email exists, a password reset link has been sent"}
    return {"message": "If the email exists, a password reset link has been sent"}


@app.post("/api/v1/auth/reset-password")
async def reset_password(token: str, new_password: str, db: Session = Depends(get_db)):
    """Reset password with token."""
    # For now, return not implemented (implement token verification later)
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="Password reset not yet implemented"
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)



