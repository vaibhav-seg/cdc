"""SQLAlchemy ORM models for CDC pipeline management."""

from datetime import datetime
from typing import Optional
import uuid
from sqlalchemy import Column, String, Integer, Boolean, DateTime, Text, JSON, Enum as SQLEnum, ForeignKey, Index
from sqlalchemy.orm import relationship
from ingestion.database.base import Base
import enum


class ConnectionType(str, enum.Enum):
    SOURCE = "source"
    TARGET = "target"


class DatabaseType(str, enum.Enum):
    POSTGRESQL = "postgresql"
    SQLSERVER = "sqlserver"
    MYSQL = "mysql"


class PipelineStatus(str, enum.Enum):
    STOPPED = "STOPPED"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    ERROR = "ERROR"


class FullLoadStatus(str, enum.Enum):
    NOT_STARTED = "NOT_STARTED"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class CDCStatus(str, enum.Enum):
    NOT_STARTED = "NOT_STARTED"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    STOPPED = "STOPPED"
    ERROR = "ERROR"


class PipelineMode(str, enum.Enum):
    FULL_LOAD_ONLY = "full_load_only"
    CDC_ONLY = "cdc_only"
    FULL_LOAD_AND_CDC = "full_load_and_cdc"


class ConnectionModel(Base):
    __tablename__ = "connections"
    
    id = Column(String(36), primary_key=True)
    name = Column(String(255), nullable=False, index=True)
    connection_type = Column(SQLEnum(ConnectionType, values_callable=lambda x: [e.value for e in x]), nullable=False)
    database_type = Column(SQLEnum(DatabaseType, values_callable=lambda x: [e.value for e in x]), nullable=False)
    host = Column(String(255), nullable=False)
    port = Column(Integer, nullable=False)
    database = Column(String(255), nullable=False)
    username = Column(String(255), nullable=False)
    password = Column(Text, nullable=False)
    schema = Column(String(255), nullable=True)
    additional_config = Column(JSON, default={})
    
    is_active = Column(Boolean, default=True)
    last_tested_at = Column(DateTime, nullable=True)
    last_test_status = Column(String(50), nullable=True)
    
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    deleted_at = Column(DateTime, nullable=True)
    
    pipelines_as_source = relationship("PipelineModel", foreign_keys="PipelineModel.source_connection_id", back_populates="source_connection")
    pipelines_as_target = relationship("PipelineModel", foreign_keys="PipelineModel.target_connection_id", back_populates="target_connection")
    test_history = relationship("ConnectionTestModel", back_populates="connection", cascade="all, delete-orphan")
    
    __table_args__ = (
        Index('idx_connection_type_active', 'connection_type', 'is_active'),
    )


class PipelineModel(Base):
    __tablename__ = "pipelines"
    
    id = Column(String(36), primary_key=True)
    name = Column(String(255), nullable=False, unique=True, index=True)
    
    source_connection_id = Column(String(36), ForeignKey('connections.id'), nullable=False)
    target_connection_id = Column(String(36), ForeignKey('connections.id'), nullable=False)
    
    source_database = Column(String(255), nullable=False)
    source_schema = Column(String(255), nullable=False)
    source_tables = Column(JSON, nullable=False)
    
    target_database = Column(String(255), nullable=True)
    target_schema = Column(String(255), nullable=True)
    target_tables = Column(JSON, nullable=True)
    
    mode = Column(SQLEnum(PipelineMode, values_callable=lambda x: [e.value for e in x]), default=PipelineMode.FULL_LOAD_AND_CDC, nullable=False)
    
    enable_full_load = Column(Boolean, default=True)
    full_load_status = Column(SQLEnum(FullLoadStatus, values_callable=lambda x: [e.value for e in x]), default=FullLoadStatus.NOT_STARTED)
    full_load_lsn = Column(Text, nullable=True)
    full_load_completed_at = Column(DateTime, nullable=True)
    
    cdc_status = Column(SQLEnum(CDCStatus, values_callable=lambda x: [e.value for e in x]), default=CDCStatus.NOT_STARTED)
    status = Column(SQLEnum(PipelineStatus, values_callable=lambda x: [e.value for e in x]), default=PipelineStatus.STOPPED)
    
    debezium_connector_name = Column(String(255), nullable=True)
    sink_connector_name = Column(String(255), nullable=True)
    kafka_topics = Column(JSON, default=[])
    
    debezium_config = Column(JSON, default={})
    sink_config = Column(JSON, default={})
    
    auto_create_target = Column(Boolean, default=True)
    target_table_mapping = Column(JSON, nullable=True)  # Dict mapping source_table -> target_table
    table_filter = Column(String(500), nullable=True)
    
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    deleted_at = Column(DateTime, nullable=True)
    
    source_connection = relationship("ConnectionModel", foreign_keys=[source_connection_id], back_populates="pipelines_as_source")
    target_connection = relationship("ConnectionModel", foreign_keys=[target_connection_id], back_populates="pipelines_as_target")
    runs = relationship("PipelineRunModel", back_populates="pipeline", cascade="all, delete-orphan")
    metrics = relationship("PipelineMetricsModel", back_populates="pipeline", cascade="all, delete-orphan")
    
    __table_args__ = (
        Index('idx_pipeline_status', 'status'),
        Index('idx_pipeline_cdc_status', 'cdc_status'),
    )


class PipelineRunModel(Base):
    __tablename__ = "pipeline_runs"
    
    id = Column(String(36), primary_key=True)
    pipeline_id = Column(String(36), ForeignKey('pipelines.id'), nullable=False)
    
    run_type = Column(String(50), nullable=False)
    status = Column(String(50), nullable=False)
    
    started_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    completed_at = Column(DateTime, nullable=True)
    
    rows_processed = Column(Integer, default=0)
    errors_count = Column(Integer, default=0)
    error_message = Column(Text, nullable=True)
    
    run_metadata = Column(JSON, default={})
    
    pipeline = relationship("PipelineModel", back_populates="runs")
    
    __table_args__ = (
        Index('idx_run_pipeline_started', 'pipeline_id', 'started_at'),
    )


class ConnectionTestModel(Base):
    __tablename__ = "connection_tests"
    
    id = Column(String(36), primary_key=True)
    connection_id = Column(String(36), ForeignKey('connections.id'), nullable=False)
    
    test_status = Column(String(50), nullable=False)
    response_time_ms = Column(Integer, nullable=True)
    error_message = Column(Text, nullable=True)
    
    tested_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    
    connection = relationship("ConnectionModel", back_populates="test_history")
    
    __table_args__ = (
        Index('idx_test_connection_tested', 'connection_id', 'tested_at'),
    )


class PipelineMetricsModel(Base):
    __tablename__ = "pipeline_metrics"
    
    id = Column(String(36), primary_key=True)
    pipeline_id = Column(String(36), ForeignKey('pipelines.id'), nullable=False)
    
    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    
    throughput_events_per_sec = Column(Integer, default=0)
    lag_seconds = Column(Integer, default=0)
    error_count = Column(Integer, default=0)
    bytes_processed = Column(Integer, default=0)
    
    source_offset = Column(Text, nullable=True)
    target_offset = Column(Text, nullable=True)
    
    connector_status = Column(JSON, default={})
    
    pipeline = relationship("PipelineModel", back_populates="metrics")
    
    __table_args__ = (
        Index('idx_metrics_pipeline_timestamp', 'pipeline_id', 'timestamp'),
    )


class AlertRuleModel(Base):
    __tablename__ = "alert_rules"
    
    id = Column(String(36), primary_key=True)
    name = Column(String(255), nullable=False)
    
    metric = Column(String(100), nullable=False)
    condition = Column(String(50), nullable=False)
    threshold = Column(Integer, nullable=False)
    duration_seconds = Column(Integer, default=60)
    
    severity = Column(String(50), nullable=False)
    channels = Column(JSON, default=[])
    
    enabled = Column(Boolean, default=True)
    
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    
    alerts = relationship("AlertHistoryModel", back_populates="rule", cascade="all, delete-orphan")


class AlertHistoryModel(Base):
    __tablename__ = "alert_history"
    
    id = Column(String(36), primary_key=True)
    rule_id = Column(String(36), ForeignKey('alert_rules.id'), nullable=False)
    pipeline_id = Column(String(36), nullable=True)
    
    status = Column(String(50), nullable=False)
    message = Column(Text, nullable=False)
    
    triggered_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    resolved_at = Column(DateTime, nullable=True)
    acknowledged_at = Column(DateTime, nullable=True)
    
    alert_metadata = Column(JSON, default={})
    
    rule = relationship("AlertRuleModel", back_populates="alerts")
    
    __table_args__ = (
        Index('idx_alert_triggered', 'triggered_at'),
        Index('idx_alert_status', 'status'),
    )


class AuditLogModel(Base):
    __tablename__ = "audit_logs"
    
    id = Column(String(36), primary_key=True)
    
    entity_type = Column(String(50), nullable=False)
    entity_id = Column(String(36), nullable=False)
    action = Column(String(50), nullable=False)
    
    user_id = Column(String(36), nullable=True)
    
    old_values = Column(JSON, nullable=True)
    new_values = Column(JSON, nullable=True)
    
    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False)
    
    __table_args__ = (
        Index('idx_audit_entity', 'entity_type', 'entity_id'),
        Index('idx_audit_timestamp', 'timestamp'),
    )


class UserModel(Base):
    """User model for authentication and authorization."""
    __tablename__ = "users"
    
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    email = Column(String(255), unique=True, nullable=False, index=True)
    full_name = Column(String(255), nullable=False)
    hashed_password = Column(Text, nullable=False)
    role_name = Column(String(50), nullable=False, default="user")  # 'user', 'operator', 'viewer', 'admin'
    is_active = Column(Boolean, default=True, nullable=False)
    is_superuser = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    
    __table_args__ = (
        Index('idx_users_email', 'email'),
    )
