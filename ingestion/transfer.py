"""Data transfer utility for copying data between databases."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from ingestion.connectors.base_connector import BaseConnector
from ingestion.connectors.sqlserver import SQLServerConnector
from ingestion.connectors.postgresql import PostgreSQLConnector

logger = logging.getLogger(__name__)


class DataTransfer:
    """Utility class for transferring data between databases.
    
    Supports:
    - SQL Server → SQL Server
    - PostgreSQL → PostgreSQL
    - SQL Server → PostgreSQL (with type mapping)
    - PostgreSQL → SQL Server (with type mapping)
    """

    # Type mapping from SQL Server to PostgreSQL
    SQLSERVER_TO_POSTGRESQL_TYPE_MAP = {
        "int": "integer",
        "bigint": "bigint",
        "smallint": "smallint",
        "tinyint": "smallint",  # PostgreSQL doesn't have tinyint
        "bit": "boolean",
        "decimal": "numeric",
        "numeric": "numeric",
        "float": "double precision",
        "real": "real",
        "money": "numeric(19,4)",
        "smallmoney": "numeric(10,4)",
        "char": "char",
        "varchar": "varchar",
        "nchar": "char",
        "nvarchar": "varchar",
        "text": "text",
        "ntext": "text",
        "date": "date",
        "time": "time",
        "datetime": "timestamp",
        "datetime2": "timestamp",
        "smalldatetime": "timestamp",
        "datetimeoffset": "timestamp with time zone",
        "timestamp": "bytea",  # SQL Server timestamp is binary
        "binary": "bytea",
        "varbinary": "bytea",
        "image": "bytea",
        "uniqueidentifier": "uuid",
        "xml": "xml",
    }

    # Type mapping from PostgreSQL to SQL Server
    POSTGRESQL_TO_SQLSERVER_TYPE_MAP = {
        "integer": "int",
        "bigint": "bigint",
        "smallint": "smallint",
        "boolean": "bit",
        "numeric": "decimal",
        "decimal": "decimal",
        "double precision": "float",
        "real": "real",
        "char": "char",
        "character": "char",
        "varchar": "varchar",
        "character varying": "varchar",
        "text": "text",
        "date": "date",
        "time": "time",
        "timestamp": "datetime2",
        "timestamp without time zone": "datetime2",
        "timestamp with time zone": "datetimeoffset",
        "bytea": "varbinary",
        "uuid": "uniqueidentifier",
        "xml": "xml",
    }

    def __init__(
        self,
        source_connector: BaseConnector,
        target_connector: BaseConnector
    ):
        """Initialize data transfer utility.

        Args:
            source_connector: Source database connector instance
            target_connector: Target database connector instance
        """
        self.source = source_connector
        self.target = target_connector
        self._validate_connectors()

    def _validate_connectors(self) -> None:
        """Validate that connectors are properly initialized."""
        if not isinstance(self.source, BaseConnector):
            raise ValueError("Source connector must be a BaseConnector instance")
        if not isinstance(self.target, BaseConnector):
            raise ValueError("Target connector must be a BaseConnector instance")

    def _get_type_mapping(
        self,
        source_type: str,
        target_type: str
    ) -> Optional[str]:
        """Get mapped data type for cross-database transfers.

        Args:
            source_type: Source database type
            target_type: Target database type ('sqlserver' or 'postgresql')

        Returns:
            Mapped type name or None if no mapping exists
        """
        source_type_lower = source_type.lower().split("(")[0].strip()

        if isinstance(self.source, SQLServerConnector) and isinstance(self.target, PostgreSQLConnector):
            return self.SQLSERVER_TO_POSTGRESQL_TYPE_MAP.get(source_type_lower)
        elif isinstance(self.source, PostgreSQLConnector) and isinstance(self.target, SQLServerConnector):
            return self.POSTGRESQL_TO_SQLSERVER_TYPE_MAP.get(source_type_lower)

        # Same database type, no mapping needed
        return None

    def transfer_table(
        self,
        table_name: str,
        source_database: Optional[str] = None,
        source_schema: Optional[str] = None,
        target_database: Optional[str] = None,
        target_schema: Optional[str] = None,
        transfer_schema: bool = True,
        transfer_data: bool = True,
        batch_size: int = 1000,
        create_if_not_exists: bool = True
    ) -> Dict[str, Any]:
        """Transfer a single table from source to target database.

        Args:
            table_name: Name of the table to transfer
            source_database: Source database name (optional)
            source_schema: Source schema name (optional)
            target_database: Target database name (optional)
            target_schema: Target schema name (optional)
            transfer_schema: Whether to transfer/create table schema
            transfer_data: Whether to transfer table data
            batch_size: Number of rows to insert per batch
            create_if_not_exists: Whether to create table if it doesn't exist

        Returns:
            Dictionary with transfer results
        """
        logger.info(
            f"Starting table transfer: {table_name} from "
            f"{source_database}.{source_schema} to {target_database}.{target_schema}"
        )

        result = {
            "table_name": table_name,
            "schema_transferred": False,
            "data_transferred": False,
            "rows_transferred": 0,
            "errors": []
        }

        try:
            # Transfer schema if requested
            if transfer_schema:
                try:
                    self.transfer_schema(
                        table_name=table_name,
                        source_database=source_database,
                        source_schema=source_schema,
                        target_database=target_database,
                        target_schema=target_schema,
                        create_if_not_exists=create_if_not_exists
                    )
                    result["schema_transferred"] = True
                except Exception as e:
                    error_msg = f"Schema transfer failed: {str(e)}"
                    logger.error(error_msg)
                    result["errors"].append(error_msg)
                    if not create_if_not_exists:
                        raise

            # Transfer data if requested
            if transfer_data:
                try:
                    rows_transferred = self.transfer_data(
                        table_name=table_name,
                        source_database=source_database,
                        source_schema=source_schema,
                        target_database=target_database,
                        target_schema=target_schema,
                        batch_size=batch_size
                    )
                    result["data_transferred"] = True
                    result["rows_transferred"] = rows_transferred
                except Exception as e:
                    error_msg = f"Data transfer failed: {str(e)}"
                    logger.error(error_msg)
                    result["errors"].append(error_msg)
                    raise

            logger.info(
                f"Table transfer completed: {table_name} "
                f"({result['rows_transferred']} rows transferred)"
            )

        except Exception as e:
            logger.error(f"Table transfer failed for {table_name}: {e}")
            result["errors"].append(str(e))

        return result

    def transfer_tables(
        self,
        tables: List[str],
        source_database: Optional[str] = None,
        source_schema: Optional[str] = None,
        target_database: Optional[str] = None,
        target_schema: Optional[str] = None,
        transfer_schema: bool = True,
        transfer_data: bool = True,
        batch_size: int = 1000
    ) -> Dict[str, Any]:
        """Transfer multiple tables from source to target database.

        Args:
            tables: List of table names to transfer
            source_database: Source database name (optional)
            source_schema: Source schema name (optional)
            target_database: Target database name (optional)
            target_schema: Target schema name (optional)
            transfer_schema: Whether to transfer/create table schemas
            transfer_data: Whether to transfer table data
            batch_size: Number of rows to insert per batch

        Returns:
            Dictionary with transfer results for all tables
        """
        results = {
            "tables_processed": len(tables),
            "tables_successful": 0,
            "tables_failed": 0,
            "total_rows_transferred": 0,
            "tables": []
        }

        for table_name in tables:
            try:
                table_result = self.transfer_table(
                    table_name=table_name,
                    source_database=source_database,
                    source_schema=source_schema,
                    target_database=target_database,
                    target_schema=target_schema,
                    transfer_schema=transfer_schema,
                    transfer_data=transfer_data,
                    batch_size=batch_size
                )

                results["tables"].append(table_result)

                if table_result["errors"]:
                    results["tables_failed"] += 1
                else:
                    results["tables_successful"] += 1
                    results["total_rows_transferred"] += table_result["rows_transferred"]

            except Exception as e:
                logger.error(f"Failed to transfer table {table_name}: {e}")
                results["tables_failed"] += 1
                results["tables"].append({
                    "table_name": table_name,
                    "error": str(e),
                    "schema_transferred": False,
                    "data_transferred": False,
                    "rows_transferred": 0
                })

        logger.info(
            f"Bulk transfer completed: {results['tables_successful']} successful, "
            f"{results['tables_failed']} failed, "
            f"{results['total_rows_transferred']} total rows transferred"
        )

        return results

    def transfer_schema(
        self,
        table_name: str,
        source_database: Optional[str] = None,
        source_schema: Optional[str] = None,
        target_database: Optional[str] = None,
        target_schema: Optional[str] = None,
        create_if_not_exists: bool = True
    ) -> None:
        """Transfer table schema (DDL) from source to target.

        Args:
            table_name: Name of the table
            source_database: Source database name (optional)
            source_schema: Source schema name (optional)
            target_database: Target database name (optional)
            target_schema: Target schema name (optional)
            create_if_not_exists: Whether to create table if it doesn't exist

        Raises:
            NotImplementedError: If cross-database schema transfer is not supported
        """
        # Extract schema from source
        source_schema_info = self.source.extract_schema(
            database=source_database,
            schema=source_schema,
            table=table_name
        )

        if not source_schema_info.get("tables"):
            raise ValueError(f"Table {table_name} not found in source database")

        source_table = source_schema_info["tables"][0]
        source_columns = source_table["columns"]

        # Generate CREATE TABLE statement for target
        if isinstance(self.target, SQLServerConnector):
            self._create_sqlserver_table(
                table_name, source_columns, target_database, target_schema, create_if_not_exists
            )
        elif isinstance(self.target, PostgreSQLConnector):
            self._create_postgresql_table(
                table_name, source_columns, target_database, target_schema, create_if_not_exists
            )
        else:
            raise NotImplementedError(
                f"Schema transfer to {type(self.target).__name__} is not yet supported"
            )

    def _create_sqlserver_table(
        self,
        table_name: str,
        columns: List[Dict[str, Any]],
        database: Optional[str],
        schema: Optional[str],
        create_if_not_exists: bool
    ) -> None:
        """Create SQL Server table from column definitions."""
        schema_name = schema or "dbo"
        conn = self.target.connect()
        cursor = conn.cursor()

        try:
            if database:
                cursor.execute(f"USE [{database}]")

            # Check if table exists
            check_query = """
                SELECT COUNT(*) 
                FROM INFORMATION_SCHEMA.TABLES 
                WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ?
            """
            cursor.execute(check_query, (schema_name, table_name))
            exists = cursor.fetchone()[0] > 0

            if exists and not create_if_not_exists:
                logger.info(f"Table {schema_name}.{table_name} already exists, skipping creation")
                return

            if exists:
                # Drop existing table
                drop_query = f"DROP TABLE [{schema_name}].[{table_name}]"
                cursor.execute(drop_query)
                logger.info(f"Dropped existing table {schema_name}.{table_name}")

            # Build column definitions
            column_defs = []
            for col in columns:
                col_name = col["name"]
                data_type = col["data_type"]
                is_nullable = col.get("is_nullable", True)
                default_value = col.get("default_value")

                # Map type if needed
                mapped_type = self._get_type_mapping(data_type, "sqlserver")
                if mapped_type:
                    data_type = mapped_type

                nullable = "NULL" if is_nullable else "NOT NULL"
                default = f" DEFAULT {default_value}" if default_value else ""

                column_defs.append(f"[{col_name}] {data_type} {nullable}{default}")

            # Create table
            create_query = f"""
                CREATE TABLE [{schema_name}].[{table_name}] (
                    {', '.join(column_defs)}
                )
            """
            cursor.execute(create_query)
            conn.commit()
            logger.info(f"Created table {schema_name}.{table_name}")

        except Exception as e:
            conn.rollback()
            logger.error(f"Failed to create SQL Server table: {e}")
            raise
        finally:
            cursor.close()
            conn.close()

    def _create_postgresql_table(
        self,
        table_name: str,
        columns: List[Dict[str, Any]],
        database: Optional[str],
        schema: Optional[str],
        create_if_not_exists: bool
    ) -> None:
        """Create PostgreSQL table from column definitions."""
        from psycopg2 import sql

        schema_name = schema or "public"
        conn = self.target.connect()
        cursor = conn.cursor()

        try:
            # Check if table exists
            check_query = """
                SELECT COUNT(*) 
                FROM information_schema.tables 
                WHERE table_schema = %s AND table_name = %s
            """
            cursor.execute(check_query, (schema_name, table_name))
            exists = cursor.fetchone()[0] > 0

            if exists and not create_if_not_exists:
                logger.info(f"Table {schema_name}.{table_name} already exists, skipping creation")
                return

            if exists:
                # Drop existing table
                drop_query = sql.SQL("DROP TABLE {}.{}").format(
                    sql.Identifier(schema_name),
                    sql.Identifier(table_name)
                )
                cursor.execute(drop_query)
                logger.info(f"Dropped existing table {schema_name}.{table_name}")

            # Build column definitions
            column_defs = []
            for col in columns:
                col_name = col["name"]
                data_type = col["data_type"]
                is_nullable = col.get("is_nullable", True)
                default_value = col.get("default_value")

                # Map type if needed
                mapped_type = self._get_type_mapping(data_type, "postgresql")
                if mapped_type:
                    data_type = mapped_type

                nullable = "" if is_nullable else " NOT NULL"
                
                # Handle default values - convert SQL Server functions to PostgreSQL equivalents
                default = ""
                if default_value:
                    default_str = str(default_value).upper()
                    # Convert SQL Server functions to PostgreSQL equivalents
                    if "GETDATE()" in default_str:
                        default = " DEFAULT CURRENT_TIMESTAMP"
                    elif "GETUTCDATE()" in default_str:
                        default = " DEFAULT (NOW() AT TIME ZONE 'UTC')"
                    elif "NEWID()" in default_str or "NEWSEQUENTIALID()" in default_str:
                        default = " DEFAULT gen_random_uuid()"
                    elif default_str.startswith("((") and default_str.endswith("))"):
                        # Remove extra parentheses from SQL Server defaults
                        default_val = default_str[2:-2].strip()
                        if "GETDATE()" in default_val:
                            default = " DEFAULT CURRENT_TIMESTAMP"
                        else:
                            default = f" DEFAULT {default_val}"
                    else:
                        default = f" DEFAULT {default_value}"

                column_defs.append(
                    sql.SQL("{} {}{}{}").format(
                        sql.Identifier(col_name),
                        sql.SQL(data_type),
                        sql.SQL(nullable),
                        sql.SQL(default)
                    )
                )

            # Create table
            create_query = sql.SQL("CREATE TABLE {}.{} ({})").format(
                sql.Identifier(schema_name),
                sql.Identifier(table_name),
                sql.SQL(", ").join(column_defs)
            )
            cursor.execute(create_query)
            conn.commit()
            logger.info(f"Created table {schema_name}.{table_name}")

        except Exception as e:
            conn.rollback()
            logger.error(f"Failed to create PostgreSQL table: {e}")
            raise
        finally:
            cursor.close()
            conn.close()

    def transfer_data(
        self,
        table_name: str,
        source_database: Optional[str] = None,
        source_schema: Optional[str] = None,
        target_database: Optional[str] = None,
        target_schema: Optional[str] = None,
        batch_size: int = 1000
    ) -> int:
        """Transfer table data (DML) from source to target.

        Args:
            table_name: Name of the table
            source_database: Source database name (optional)
            source_schema: Source schema name (optional)
            target_database: Target database name (optional)
            target_schema: Target schema name (optional)
            batch_size: Number of rows to insert per batch

        Returns:
            Number of rows transferred
        """
        # Extract data from source in batches
        offset = 0
        total_rows = 0

        while True:
            # Get batch of data from source
            source_data = self.source.extract_data(
                database=source_database or self.source.config.get("database"),
                schema=source_schema or self.source.config.get("schema", "dbo" if isinstance(self.source, SQLServerConnector) else "public"),
                table_name=table_name,
                limit=batch_size,
                offset=offset
            )

            if not source_data.get("rows"):
                break

            rows = source_data["rows"]
            column_names = source_data["column_names"]

            # Insert batch into target
            self._insert_batch(
                table_name=table_name,
                rows=rows,
                column_names=column_names,
                target_database=target_database,
                target_schema=target_schema
            )

            total_rows += len(rows)
            offset += len(rows)

            logger.info(
                f"Transferred {total_rows} rows for table {table_name} "
                f"(batch of {len(rows)} rows)"
            )

            if not source_data.get("has_more", False):
                break

        logger.info(f"Data transfer completed: {total_rows} rows transferred for {table_name}")
        return total_rows

    def _insert_batch(
        self,
        table_name: str,
        rows: List[List[Any]],
        column_names: List[str],
        target_database: Optional[str],
        target_schema: Optional[str]
    ) -> None:
        """Insert a batch of rows into target database."""
        if isinstance(self.target, SQLServerConnector):
            self._insert_batch_sqlserver(
                table_name, rows, column_names, target_database, target_schema
            )
        elif isinstance(self.target, PostgreSQLConnector):
            self._insert_batch_postgresql(
                table_name, rows, column_names, target_database, target_schema
            )
        else:
            raise NotImplementedError(
                f"Data insertion to {type(self.target).__name__} is not yet supported"
            )

    def _insert_batch_sqlserver(
        self,
        table_name: str,
        rows: List[List[Any]],
        column_names: List[str],
        database: Optional[str],
        schema: Optional[str]
    ) -> None:
        """Insert batch into SQL Server."""
        schema_name = schema or "dbo"
        conn = self.target.connect()
        cursor = conn.cursor()

        try:
            if database:
                cursor.execute(f"USE [{database}]")

            # Build INSERT statement
            column_list = ", ".join([f"[{col}]" for col in column_names])
            placeholders = ", ".join(["?" for _ in column_names])
            insert_query = f"""
                INSERT INTO [{schema_name}].[{table_name}] ({column_list})
                VALUES ({placeholders})
            """

            # Execute batch insert
            cursor.executemany(insert_query, rows)
            conn.commit()

        except Exception as e:
            conn.rollback()
            logger.error(f"Failed to insert batch into SQL Server: {e}")
            raise
        finally:
            cursor.close()
            conn.close()

    def _insert_batch_postgresql(
        self,
        table_name: str,
        rows: List[List[Any]],
        column_names: List[str],
        database: Optional[str],
        schema: Optional[str]
    ) -> None:
        """Insert batch into PostgreSQL."""
        from psycopg2 import sql
        from psycopg2.extras import execute_values

        schema_name = schema or "public"
        conn = self.target.connect()
        cursor = conn.cursor()

        try:
            # Build INSERT statement
            column_list = sql.SQL(", ").join([
                sql.Identifier(col) for col in column_names
            ])
            insert_query = sql.SQL("INSERT INTO {}.{} ({}) VALUES %s").format(
                sql.Identifier(schema_name),
                sql.Identifier(table_name),
                column_list
            )

            # Execute batch insert using execute_values for better performance
            execute_values(cursor, insert_query, rows)
            conn.commit()

        except Exception as e:
            conn.rollback()
            logger.error(f"Failed to insert batch into PostgreSQL: {e}")
            raise
        finally:
            cursor.close()
            conn.close()

