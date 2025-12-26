"""Kafka Connect REST API client."""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)


class KafkaConnectClient:
    """Client for interacting with Kafka Connect REST API."""
    
    def __init__(
        self,
        base_url: str = "http://localhost:8083",
        timeout: int = 30,
        max_retries: int = 3
    ):
        """Initialize Kafka Connect client.
        
        Args:
            base_url: Base URL for Kafka Connect REST API
            timeout: Request timeout in seconds
            max_retries: Maximum number of retries for failed requests
        """
        self.base_url = base_url.rstrip('/')
        self.timeout = timeout
        self.session = requests.Session()
        
        # Configure retry strategy
        retry_strategy = Retry(
            total=max_retries,
            backoff_factor=1,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["GET", "POST", "PUT", "DELETE"]
        )
        adapter = HTTPAdapter(max_retries=retry_strategy)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)
    
    def _request(
        self,
        method: str,
        endpoint: str,
        data: Optional[Dict[str, Any]] = None,
        params: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Make HTTP request to Kafka Connect API.
        
        Args:
            method: HTTP method (GET, POST, PUT, DELETE)
            endpoint: API endpoint (without base URL)
            data: Request body data
            params: Query parameters
            
        Returns:
            Response JSON data
            
        Raises:
            requests.RequestException: If request fails
        """
        url = f"{self.base_url}{endpoint}"
        
        try:
            response = self.session.request(
                method=method,
                url=url,
                json=data,
                params=params,
                timeout=self.timeout,
                headers={"Content-Type": "application/json"}
            )
            response.raise_for_status()
            
            # Some endpoints return empty response
            if response.content:
                return response.json()
            return {}
            
        except requests.exceptions.RequestException as e:
            logger.error(f"Kafka Connect API request failed: {method} {url} - {e}")
            if hasattr(e.response, 'text'):
                logger.error(f"Response: {e.response.text}")
            raise
    
    def list_connectors(self) -> List[str]:
        """List all connector names.
        
        Returns:
            List of connector names
        """
        try:
            response = self._request("GET", "/connectors")
            return response.get("connectors", [])
        except Exception as e:
            logger.error(f"Failed to list connectors: {e}")
            return []
    
    def get_connector_info(self, connector_name: str) -> Dict[str, Any]:
        """Get connector information.
        
        Args:
            connector_name: Name of the connector
            
        Returns:
            Connector information dictionary
        """
        return self._request("GET", f"/connectors/{connector_name}")
    
    def get_connector_config(self, connector_name: str) -> Dict[str, Any]:
        """Get connector configuration.
        
        Args:
            connector_name: Name of the connector
            
        Returns:
            Connector configuration dictionary
        """
        return self._request("GET", f"/connectors/{connector_name}/config")
    
    def get_connector_status(self, connector_name: str) -> Dict[str, Any]:
        """Get connector status.
        
        Args:
            connector_name: Name of the connector
            
        Returns:
            Connector status dictionary with state and tasks
        """
        return self._request("GET", f"/connectors/{connector_name}/status")
    
    def create_connector(
        self,
        connector_name: str,
        config: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Create a new connector.
        
        Args:
            connector_name: Name of the connector
            config: Connector configuration dictionary
            
        Returns:
            Created connector information
        """
        data = {
            "name": connector_name,
            "config": config
        }
        
        logger.info(f"Creating connector: {connector_name}")
        response = self._request("POST", "/connectors", data=data)
        logger.info(f"Connector created: {connector_name}")
        return response
    
    def update_connector(
        self,
        connector_name: str,
        config: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Update connector configuration.
        
        Args:
            connector_name: Name of the connector
            config: Updated connector configuration dictionary
            
        Returns:
            Updated connector information
        """
        logger.info(f"Updating connector: {connector_name}")
        response = self._request("PUT", f"/connectors/{connector_name}/config", data=config)
        logger.info(f"Connector updated: {connector_name}")
        return response
    
    def delete_connector(self, connector_name: str) -> None:
        """Delete a connector.
        
        Args:
            connector_name: Name of the connector to delete
        """
        logger.info(f"Deleting connector: {connector_name}")
        try:
            self._request("DELETE", f"/connectors/{connector_name}")
            logger.info(f"Connector deleted: {connector_name}")
        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 404:
                logger.warning(f"Connector {connector_name} not found, skipping deletion")
            else:
                raise
    
    def restart_connector(self, connector_name: str) -> None:
        """Restart a connector.
        
        Args:
            connector_name: Name of the connector to restart
        """
        logger.info(f"Restarting connector: {connector_name}")
        self._request("POST", f"/connectors/{connector_name}/restart")
        logger.info(f"Connector restarted: {connector_name}")
    
    def pause_connector(self, connector_name: str) -> None:
        """Pause a connector.
        
        Args:
            connector_name: Name of the connector to pause
        """
        logger.info(f"Pausing connector: {connector_name}")
        self._request("PUT", f"/connectors/{connector_name}/pause")
        logger.info(f"Connector paused: {connector_name}")
    
    def resume_connector(self, connector_name: str) -> None:
        """Resume a paused connector.
        
        Args:
            connector_name: Name of the connector to resume
        """
        logger.info(f"Resuming connector: {connector_name}")
        self._request("PUT", f"/connectors/{connector_name}/resume")
        logger.info(f"Connector resumed: {connector_name}")
    
    def wait_for_connector(
        self,
        connector_name: str,
        target_state: str = "RUNNING",
        max_wait_seconds: int = 60,
        poll_interval: int = 3
    ) -> bool:
        """Wait for connector to reach target state.
        
        Args:
            connector_name: Name of the connector
            target_state: Target state to wait for (RUNNING, FAILED, etc.)
            max_wait_seconds: Maximum time to wait in seconds
            poll_interval: Polling interval in seconds
            
        Returns:
            True if connector reached target state, False if timeout
        """
        start_time = time.time()
        
        while time.time() - start_time < max_wait_seconds:
            try:
                status = self.get_connector_status(connector_name)
                connector_state = status.get("connector", {}).get("state", "UNKNOWN")
                
                logger.debug(
                    f"Connector {connector_name} state: {connector_state} "
                    f"(waiting for {target_state})"
                )
                
                if connector_state == target_state:
                    logger.info(
                        f"Connector {connector_name} reached state: {target_state}"
                    )
                    return True
                
                if connector_state == "FAILED":
                    logger.error(f"Connector {connector_name} failed")
                    return False
                
                time.sleep(poll_interval)
                
            except Exception as e:
                logger.warning(f"Error checking connector status: {e}")
                time.sleep(poll_interval)
        
        logger.warning(
            f"Timeout waiting for connector {connector_name} to reach state {target_state}"
        )
        return False
    
    def get_connector_plugins(self) -> List[Dict[str, Any]]:
        """Get list of available connector plugins.
        
        Returns:
            List of connector plugin information
        """
        try:
            response = self._request("GET", "/connector-plugins")
            return response
        except Exception as e:
            logger.error(f"Failed to get connector plugins: {e}")
            return []
    
    def validate_connector_config(
        self,
        connector_class: str,
        config: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Validate connector configuration.
        
        Args:
            connector_class: Connector class name
            config: Configuration to validate
            
        Returns:
            Validation result dictionary
        """
        # URL encode the connector class
        import urllib.parse
        encoded_class = urllib.parse.quote(connector_class, safe='')
        
        return self._request(
            "PUT",
            f"/connector-plugins/{encoded_class}/config/validate",
            data=config
        )
    
    def test_connection(self) -> bool:
        """Test connection to Kafka Connect REST API.
        
        Returns:
            True if connection is successful, False otherwise
        """
        try:
            self._request("GET", "/")
            return True
        except Exception as e:
            logger.error(f"Kafka Connect connection test failed: {e}")
            return False




