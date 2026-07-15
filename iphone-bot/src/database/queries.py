"""
Database queries for CRUD operations.
Functions for inserting, reading, updating listings.
"""

from typing import Optional, List
import psycopg2
from psycopg2.extras import RealDictCursor


def create_tables(conn) -> None:
    """
    Create necessary database tables if they don't exist.
    
    Args:
        conn: Database connection
    """
    cursor = conn.cursor()
    
    try:
        # Listings table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS listings (
                id SERIAL PRIMARY KEY,
                model VARCHAR(50) NOT NULL,
                capacity VARCHAR(10) NOT NULL,
                condition VARCHAR(20),
                price FLOAT NOT NULL,
                color VARCHAR(20),
                title TEXT,
                description TEXT,
                seller_name VARCHAR(100),
                listing_url VARCHAR(500),
                source VARCHAR(50) DEFAULT 'avito',
                baseline_price FLOAT,
                profit_margin FLOAT,
                alerted BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(listing_url)
            )
        """)
        
        # Baselines table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS price_baselines (
                id SERIAL PRIMARY KEY,
                model VARCHAR(50) NOT NULL,
                capacity VARCHAR(10) NOT NULL,
                baseline_price FLOAT NOT NULL,
                sample_size INT,
                calculated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(model, capacity)
            )
        """)

        # Subscribers table (Telegram users who ran /start and get alerts)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS subscribers (
                chat_id BIGINT PRIMARY KEY,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        conn.commit()
    finally:
        cursor.close()


def insert_listing(
    conn,
    model: str,
    capacity: str,
    price: float,
    title: str = "",
    condition: Optional[str] = None,
    color: Optional[str] = None,
    description: str = "",
    seller_name: Optional[str] = None,
    listing_url: str = "",
) -> Optional[int]:
    """
    Insert a new listing into database.
    
    Args:
        conn: Database connection
        model: iPhone model
        capacity: Storage capacity
        price: Price in rubles
        Other fields as needed
    
    Returns:
        Listing ID if successful, None if failed (e.g., duplicate URL)
    """
    cursor = conn.cursor()
    
    try:
        cursor.execute("""
            INSERT INTO listings 
            (model, capacity, price, title, condition, color, description, seller_name, listing_url)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (listing_url) DO NOTHING
            RETURNING id
        """, (model, capacity, price, title, condition, color, description, seller_name, listing_url))
        
        result = cursor.fetchone()
        conn.commit()
        
        return result[0] if result else None
    finally:
        cursor.close()


def get_listings_by_model(conn, model: str, limit: int = 100) -> List[dict]:
    """
    Get all listings of specific model.
    
    Args:
        conn: Database connection
        model: iPhone model
        limit: Maximum number to return
    
    Returns:
        List of listing dictionaries
    """
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    
    try:
        cursor.execute("""
            SELECT * FROM listings 
            WHERE model = %s 
            ORDER BY created_at DESC 
            LIMIT %s
        """, (model, limit))
        
        return cursor.fetchall()
    finally:
        cursor.close()


def get_all_listings(conn, limit: int = 1000) -> List[dict]:
    """
    Get all listings from database.
    
    Args:
        conn: Database connection
        limit: Maximum number to return
    
    Returns:
        List of listing dictionaries
    """
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    
    try:
        cursor.execute("""
            SELECT * FROM listings 
            ORDER BY created_at DESC 
            LIMIT %s
        """, (limit,))
        
        return cursor.fetchall()
    finally:
        cursor.close()


def update_listing_margin(
    conn,
    listing_id: int,
    baseline_price: float,
    profit_margin: float
) -> bool:
    """
    Update listing with calculated margin.
    
    Args:
        conn: Database connection
        listing_id: Listing ID
        baseline_price: Market baseline price
        profit_margin: Calculated margin percentage
    
    Returns:
        True if successful
    """
    cursor = conn.cursor()
    
    try:
        cursor.execute("""
            UPDATE listings
            SET baseline_price = %s, profit_margin = %s, updated_at = CURRENT_TIMESTAMP
            WHERE id = %s
        """, (baseline_price, profit_margin, listing_id))

        conn.commit()
        return cursor.rowcount > 0
    finally:
        cursor.close()


# ---------------------------------------------------------------------------
# Baselines
# ---------------------------------------------------------------------------

def get_prices_by_group(conn) -> List[dict]:
    """
    Get all listing prices grouped by (model, capacity).

    Returns:
        List of dicts: {model, capacity, prices: [float, ...]}
    """
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    try:
        cursor.execute("""
            SELECT model, capacity, array_agg(price) AS prices
            FROM listings
            WHERE price IS NOT NULL
            GROUP BY model, capacity
        """)
        return cursor.fetchall()
    finally:
        cursor.close()


def upsert_baseline(
    conn,
    model: str,
    capacity: str,
    baseline_price: float,
    sample_size: int,
) -> None:
    """Insert or update the price baseline for a model/capacity combo."""
    cursor = conn.cursor()
    try:
        cursor.execute("""
            INSERT INTO price_baselines (model, capacity, baseline_price, sample_size, calculated_at)
            VALUES (%s, %s, %s, %s, CURRENT_TIMESTAMP)
            ON CONFLICT (model, capacity)
            DO UPDATE SET
                baseline_price = EXCLUDED.baseline_price,
                sample_size = EXCLUDED.sample_size,
                calculated_at = CURRENT_TIMESTAMP
        """, (model, capacity, baseline_price, sample_size))
        conn.commit()
    finally:
        cursor.close()


def get_all_baselines(conn) -> dict:
    """
    Get all baselines as a lookup dict.

    Returns:
        Dict mapping (model, capacity) -> baseline_price
    """
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    try:
        cursor.execute("SELECT model, capacity, baseline_price FROM price_baselines")
        return {
            (row["model"], row["capacity"]): row["baseline_price"]
            for row in cursor.fetchall()
        }
    finally:
        cursor.close()


# ---------------------------------------------------------------------------
# Subscribers & alerts
# ---------------------------------------------------------------------------

def add_subscriber(conn, chat_id: int) -> None:
    """Register a Telegram chat to receive alerts (idempotent)."""
    cursor = conn.cursor()
    try:
        cursor.execute("""
            INSERT INTO subscribers (chat_id)
            VALUES (%s)
            ON CONFLICT (chat_id) DO NOTHING
        """, (chat_id,))
        conn.commit()
    finally:
        cursor.close()


def get_subscribers(conn) -> List[int]:
    """Return all subscriber chat_ids."""
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT chat_id FROM subscribers")
        return [row[0] for row in cursor.fetchall()]
    finally:
        cursor.close()


def get_assortment(conn) -> List[dict]:
    """
    Summarize what's in the DB: count and cheapest price per model.

    Returns:
        List of dicts: {model, count, cheapest}
    """
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    try:
        cursor.execute("""
            SELECT model, COUNT(*) AS count, MIN(price) AS cheapest
            FROM listings
            GROUP BY model
            ORDER BY model
        """)
        return cursor.fetchall()
    finally:
        cursor.close()


def get_unalerted_listings(conn, limit: int = 1000) -> List[dict]:
    """Get listings that have not yet been sent as an alert."""
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    try:
        cursor.execute("""
            SELECT * FROM listings
            WHERE alerted = FALSE
            ORDER BY created_at DESC
            LIMIT %s
        """, (limit,))
        return cursor.fetchall()
    finally:
        cursor.close()


def mark_alerted(conn, listing_id: int) -> None:
    """Mark a listing as already alerted so it isn't sent again."""
    cursor = conn.cursor()
    try:
        cursor.execute(
            "UPDATE listings SET alerted = TRUE WHERE id = %s", (listing_id,)
        )
        conn.commit()
    finally:
        cursor.close()
