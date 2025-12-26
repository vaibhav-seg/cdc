"""Schema service for creating and managing target database schemas and tables."""

import logging
from typing import Dict, List, Any, Optional
from datetime import datetime

from ingestion.connection_service import ConnectionService
from ingestion.connectors.postgresql import PostgreSQLConnector
from ingestion.connectors.sqlserver import SQLServerConnector
from ingestion.models import Connection

logger = logging.getLogger(__name__)


class SchemaService:
    """Service for managing target database schemas and tables."""
    
    def __init__(self):
        """Initialize schema service."""
        self.connection_service = ConnectionService()
    
    def create_target_schema(
        self,
        connection_id: str,
        schema_name: str,
        database: Optional[str] = None
    ) -> Dict[str, Any]:
        """Create schema in target database.
        
        Args:
            connection_id: Connection ID
            schema_name: Schema name to create
            database: Database name (optional)
            
        Returns:
            Creation result
        """
        try:
            from ingestion.database.models_db import ConnectionModel
            connection = self.connection_service.session.query(ConnectionModel).filter_by(
                id=connection_id
            ).first()
            
            if not connection:
                return {
                    "success": False,
                    "error": f"Connection not found: {connection_id}"
                }
            
            connector = self.connection_service._get_connector(connection)
            target_db = database or connection.database
            
            if connection.database_type == "postgresql":
                return self._create_postgresql_schema(connector, schema_name, target_db)
            elif connection.database_type == "sqlserver":
                return self._create_sqlserver_schema(connector, schema_name, target_db)
            else:
                return {
                    "success": False,
                    "error": f"Unsupported database type: {connection.database_type}"
                }
                
        except Exception as e:
            logger.error(f"Error creating schema: {e}", exc_info=True)
            return {
                "success": False,
                "error": str(e)
            }
    
    def _create_postgresql_schema(
        self,
        connector: PostgreSQLConnector,
        schema_name: str,
        database: str
    ) -> Dict[str, Any]:
        """Create PostgreSQL schema."""
        try:
            conn = connector.connect()
            cursor = conn.cursor()
            
            # Check if schema exists
            cursor.execute("""
                SELECT schema_name 
                FROM information_schema.schemata 
                WHERE schema_name = %s
            """, (schema_name,))
            exists = cursor.fetchone() is not None
            
            if exists:
                return {
                    "success": True,
                    "message": f"Schema '{schema_name}' already exists",
                    "created": False
                }
            
            # Create schema
            cursor.execute(f"CREATE SCHEMA IF NOT EXISTS {schema_name}")
            conn.commit()
            
            cursor.close()
            conn.close()
            
            return {
                "success": True,
                "message": f"Schema '{schema_name}' created successfully",
                "created": True
            }
            
        except Exception as e:
            logger.error(f"Error creating PostgreSQL schema: {e}")
            return {
                "success": False,
                "error": str(e)
            }
    
    def _create_sqlserver_schema(
        self,
        connector: SQLServerConnector,
        schema_name: str,
        database: str
    ) -> Dict[str, Any]:
        """Create SQL Server schema."""
        try:
            conn = connector.connect()
            cursor = conn.cursor()
            
            cursor.execute(f"USE [{database}]")
            
            # Check if schema exists
            cursor.execute("""
                SELECT schema_name 
                FROM information_schema.schemata 
                WHERE schema_name = ?
            """, schema_name)
            exists = cursor.fetchone() is not None
            
            if exists:
                return {
                    "success": True,
                    "message": f"Schema '{schema_name}' already exists",
                    "created": False
                }
            
            # Create schema
            cursor.execute(f"CREATE SCHEMA [{schema_name}]")
            conn.commit()
            
            cursor.close()
            conn.close()
            
            return {
                "success": True,
                "message": f"Schema '{schema_name}' created successfully",
                "created": True
            }
            
        except Exception as e:
            logger.error(f"Error creating SQL Server schema: {e}")
            return {
                "success": False,
                "error": str(e)
            }
    
    def create_target_table(
        self,
        source_connection_id: str,
        target_connection_id: str,
        table_name: str,
        source_database: Optional[str] = None,
        source_schema: Optional[str] = None,
        target_database: Optional[str] = None,
        target_schema: Optional[str] = None,
        target_table_name: Optional[str] = None
    ) -> Dict[str, Any]:
        """Create table in target database with schema from source.
        
        Args:
            source_connection_id: Source connection ID
            target_connection_id: Target connection ID
            table_name: Source table name
            source_database: Source database (optional)
            source_schema: Source schema (optional)
            target_database: Target database (optional)
            target_schema: Target schema (optional)
            target_table_name: Target table name (optional, defaults to source name)
            
        Returns:
            Creation result
        """
        try:
            # Get source table schema
            schema_info = self.connection_service.get_table_schema(
                source_connection_id,
                table_name,
                database=source_database,
                schema=source_schema
            )
            
            if not schema_info.get("success"):
                return {
                    "success": False,
                    "error": f"Failed to get source table schema: {schema_info.get('error')}"
                }
            
            source_columns = schema_info.get("columns", [])
            if not source_columns:
                return {
                    "success": False,
                    "error": f"No columns found for table {table_name}"
                }
            
            # Get connections
            from ingestion.database.models_db import ConnectionModel
            source_conn = self.connection_service.session.query(ConnectionModel).filter_by(
                id=source_connection_id
            ).first()
            
            target_conn = self.connection_service.session.query(ConnectionModel).filter_by(
                id=target_connection_id
            ).first()
            
            if not source_conn or not target_conn:
                return {
                    "success": False,
                    "error": "Source or target connection not found"
                }
            
            # Get connectors
            source_config = {
                "host": source_conn.host,
                "port": source_conn.port,
                "database": source_conn.database,
                "user": source_conn.username,
                "password": source_conn.password
            }
            if source_conn.schema:
                source_config["schema"] = source_conn.schema
            
            target_config = {
                "host": target_conn.host,
                "port": target_conn.port,
                "database": target_conn.database,
                "user": target_conn.username,
                "password": target_conn.password
            }
            if target_conn.schema:
                target_config["schema"] = target_conn.schema
            
            if source_conn.database_type == "postgresql":
                source_connector = PostgreSQLConnector(source_config)
            elif source_conn.database_type == "sqlserver":
                source_connector = SQLServerConnector(source_config)
            else:
                return {"success": False, "error": f"Unsupported source type: {source_conn.database_type}"}
            
            if target_conn.database_type == "postgresql":
                target_connector = PostgreSQLConnector(target_config)
            elif target_conn.database_type == "sqlserver":
                target_connector = SQLServerConnector(target_config)
            else:
                return {"success": False, "error": f"Unsupported target type: {target_conn.database_type}"}
            
            # Use DataTransfer to create table
            from ingestion.transfer import DataTransfer
            transfer = DataTransfer(source_connector, target_connector)
            
            target_table = target_table_name or table_name
            target_db = target_database or target_conn.database
            target_sch = target_schema or target_conn.schema or ("public" if target_conn.database_type == "postgresql" else "dbo")
            
            # Create table with schema only
            transfer.transfer_tables(
                tables=[table_name],
                source_database=source_database or source_conn.database,
                source_schema=source_schema or source_conn.schema or "public",
                target_database=target_db,
                target_schema=target_sch,
                transfer_schema=True,
                transfer_data=False,  # Only create schema, no data
                batch_size=1000
            )
            
            return {
                "success": True,
                "message": f"Table '{target_table}' created successfully in {target_db}.{target_sch}",
                "table_name": target_table,
                "database": target_db,
                "schema": target_sch,
                "column_count": len(source_columns)
            }
            
        except Exception as e:
            logger.error(f"Error creating target table: {e}", exc_info=True)
            return {
                "success": False,
                "error": str(e)
            }
    
    def sync_schema(
        self,
        source_connection_id: str,
        target_connection_id: str,
        table_name: str,
        source_database: Optional[str] = None,
        source_schema: Optional[str] = None,
        target_database: Optional[str] = None,
        target_schema: Optional[str] = None,
        target_table_name: Optional[str] = None
    ) -> Dict[str, Any]:
        """Update target schema to match source.
        
        Args:
            source_connection_id: Source connection ID
            target_connection_id: Target connection ID
            table_name: Source table name
            source_database: Source database (optional)
            source_schema: Source schema (optional)
            target_database: Target database (optional)
            target_schema: Target schema (optional)
            target_table_name: Target table name (optional)
            
        Returns:
            Sync result with changes
        """
        try:
            # Get source and target schemas
            source_schema_info = self.connection_service.get_table_schema(
                source_connection_id,
                table_name,
                database=source_database,
                schema=source_schema
            )
            
            if not source_schema_info.get("success"):
                return {
                    "success": False,
                    "error": f"Failed to get source schema: {source_schema_info.get('error')}"
                }
            
            target_table = target_table_name or table_name
            target_schema_info = self.connection_service.get_table_schema(
                target_connection_id,
                target_table,
                database=target_database,
                schema=target_schema
            )
            
            if not target_schema_info.get("success"):
                # Table doesn't exist, create it
                return self.create_target_table(
                    source_connection_id,
                    target_connection_id,
                    table_name,
                    source_database=source_database,
                    source_schema=source_schema,
                    target_database=target_database,
                    target_schema=target_schema,
                    target_table_name=target_table_name
                )
            
            # Compare schemas and generate ALTER statements
            source_columns = {col["name"]: col for col in source_schema_info.get("columns", [])}
            target_columns = {col["name"]: col for col in target_schema_info.get("columns", [])}
            
            changes = {
                "added_columns": [],
                "removed_columns": [],
                "modified_columns": []
            }
            
            # Find added columns
            for col_name, col_info in source_columns.items():
                if col_name not in target_columns:
                    changes["added_columns"].append(col_info)
            
            # Find removed columns
            for col_name in target_columns:
                if col_name not in source_columns:
                    changes["removed_columns"].append(target_columns[col_name])
            
            # Find modified columns
            for col_name in source_columns:
                if col_name in target_columns:
                    source_col = source_columns[col_name]
                    target_col = target_columns[col_name]
                    if (source_col.get("data_type") != target_col.get("data_type") or
                        source_col.get("is_nullable") != target_col.get("is_nullable")):
                        changes["modified_columns"].append({
                            "column": col_name,
                            "source": source_col,
                            "target": target_col
                        })
            
            return {
                "success": True,
                "message": "Schema comparison completed",
                "changes": changes,
                "has_changes": len(changes["added_columns"]) > 0 or len(changes["removed_columns"]) > 0 or len(changes["modified_columns"]) > 0
            }
            
        except Exception as e:
            logger.error(f"Error syncing schema: {e}", exc_info=True)
            return {
                "success": False,
                "error": str(e)
            }
    
    def validate_schema_compatibility(
        self,
        source_connection_id: str,
        target_connection_id: str,
        table_name: str,
        source_database: Optional[str] = None,
        source_schema: Optional[str] = None,
        target_database: Optional[str] = None,
        target_schema: Optional[str] = None
    ) -> Dict[str, Any]:
        """Check if source and target schemas are compatible.
        
        Args:
            source_connection_id: Source connection ID
            target_connection_id: Target connection ID
            table_name: Table name
            source_database: Source database (optional)
            source_schema: Source schema (optional)
            target_database: Target database (optional)
            target_schema: Target schema (optional)
            
        Returns:
            Compatibility validation result
        """
        try:
            # Get source schema
            source_schema_info = self.connection_service.get_table_schema(
                source_connection_id,
                table_name,
                database=source_database,
                schema=source_schema
            )
            
            if not source_schema_info.get("success"):
                return {
                    "compatible": False,
                    "error": f"Failed to get source schema: {source_schema_info.get('error')}"
                }
            
            source_columns = source_schema_info.get("columns", [])
            
            # Check if target table exists
            target_schema_info = self.connection_service.get_table_schema(
                target_connection_id,
                table_name,
                database=target_database,
                schema=target_schema
            )
            
            if not target_schema_info.get("success"):
                # Table doesn't exist - compatible (can be created)
                return {
                    "compatible": True,
                    "message": "Target table does not exist - can be created",
                    "source_columns": len(source_columns),
                    "target_columns": 0
                }
            
            target_columns = target_schema_info.get("columns", [])
            
            # Basic compatibility check
            source_col_names = {col["name"] for col in source_columns}
            target_col_names = {col["name"] for col in target_columns}
            
            missing_in_target = source_col_names - target_col_names
            extra_in_target = target_col_names - source_col_names
            
            compatible = len(missing_in_target) == 0
            
            return {
                "compatible": compatible,
                "message": "Compatible" if compatible else "Incompatible - missing columns in target",
                "source_columns": len(source_columns),
                "target_columns": len(target_columns),
                "missing_columns": list(missing_in_target),
                "extra_columns": list(extra_in_target)
            }
            
        except Exception as e:
            logger.error(f"Error validating schema compatibility: {e}", exc_info=True)
            return {
                "compatible": False,
                "error": str(e)
            }

