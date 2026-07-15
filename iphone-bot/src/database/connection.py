"""
Database connection module.
Manages PostgreSQL connection pool.
"""

from typing import Optional
import psycopg2
from psycopg2 import pool
from config import config


class DatabaseConnection:
    """PostgreSQL connection manager."""
    
    _connection_pool: Optional[psycopg2.pool.SimpleConnectionPool] = None
    
    @classmethod
    def initialize(cls, min_connections: int = 5, max_connections: int = 20) -> None:
        """
        Initialize connection pool.
        
        Args:
            min_connections: Minimum pool size
            max_connections: Maximum pool size
        """
        if cls._connection_pool is not None:
            return
        
        cls._connection_pool = psycopg2.pool.SimpleConnectionPool(
            min_connections,
            max_connections,
            host=config.DB_HOST,
            port=config.DB_PORT,
            database=config.DB_NAME,
            user=config.DB_USER,
            password=config.DB_PASSWORD
        )
    
    @classmethod
    def get_connection(cls):
        """
        Get connection from pool.
        
        Returns:
            psycopg2 connection object
        """
        if cls._connection_pool is None:
            cls.initialize()
        
        return cls._connection_pool.getconn()
    
    @classmethod
    def return_connection(cls, conn) -> None:
        """
        Return connection to pool.
        
        Args:
            conn: Connection object
        """
        if cls._connection_pool is not None:
            cls._connection_pool.putconn(conn)
    
    @classmethod
    def close_all(cls) -> None:
        """Close all connections in pool."""
        if cls._connection_pool is not None:
            cls._connection_pool.closeall()
            cls._connection_pool = None


def get_db_connection():
    """
    Get database connection (convenience function).
    
    Returns:
        psycopg2 connection
    """
    return DatabaseConnection.get_connection()
