"""FastAPI REST API for CDC pipeline management."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

try:
    from fastapi import FastAPI, HTTPException, status
    from fastapi.responses import JSONResponse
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
from ingestion.models import Connection, Pipeline, PipelineStatus, FullLoadStatus, CDCStatus

logger = logging.getLogger(__name__)

# Initialize FastAPI app
app = FastAPI(title="CDC Pipeline API", version="1.0.0")

# Initialize services (in-memory for now)
cdc_manager = CDCManager()
pipeline_service = PipelineService(cdc_manager)


# Pydantic models for request/response
class ConnectionCreate(BaseModel):
    """Connection creation request model."""
    name: str
    connection_type: str = Field(..., description="'source' or 'target'")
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
    enable_full_load: bool = True


# API Endpoints

@app.get("/")
async def root():
    """Root endpoint."""
    return {"message": "CDC Pipeline API", "version": "1.0.0"}


@app.post("/api/connections", status_code=status.HTTP_201_CREATED)
async def create_connection(connection_data: ConnectionCreate) -> Dict[str, Any]:
    """Create a new database connection.
    
    Args:
        connection_data: Connection data
        
    Returns:
        Created connection
    """
    try:
        connection = Connection(
            id=str(uuid.uuid4()),
            name=connection_data.name,
            connection_type=connection_data.connection_type,
            database_type=connection_data.database_type,
            host=connection_data.host,
            port=connection_data.port,
            database=connection_data.database,
            username=connection_data.username,
            password=connection_data.password,
            schema=connection_data.schema,
            additional_config=connection_data.additional_config or {}
        )
        
        cdc_manager.add_connection(connection)
        
        return connection.to_dict()
        
    except Exception as e:
        logger.error(f"Failed to create connection: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@app.get("/api/connections")
async def list_connections() -> List[Dict[str, Any]]:
    """List all connections.
    
    Returns:
        List of connections
    """
    return [
        conn.to_dict()
        for conn in cdc_manager.connection_store.values()
    ]


@app.get("/api/connections/{connection_id}")
async def get_connection(connection_id: str) -> Dict[str, Any]:
    """Get connection by ID.
    
    Args:
        connection_id: Connection ID
        
    Returns:
        Connection details
    """
    connection = cdc_manager.get_connection(connection_id)
    if not connection:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Connection not found: {connection_id}"
        )
    return connection.to_dict()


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
            enable_full_load=pipeline_data.enable_full_load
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


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)



