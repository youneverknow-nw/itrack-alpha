"""
File storage module for listings (JSON format).
Functions for loading, saving, and appending listings.
"""

import json
from pathlib import Path
from typing import Optional
from datetime import datetime


def load_listings_from_json(filepath: str) -> list[dict]:
    """
    Load listings from JSON file.
    
    Args:
        filepath: Path to JSON file
    
    Returns:
        List of listing dictionaries, or empty list if file doesn't exist
    
    Raises:
        json.JSONDecodeError: If file is corrupted
    
    Example:
        >>> listings = load_listings_from_json("listings.json")
    """
    path = Path(filepath)

    if not path.exists():
        return []

    if path.stat().st_size == 0:
        return []

    try:
        with open(filepath, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except json.JSONDecodeError as e:
        raise json.JSONDecodeError(
            f"Failed to parse JSON from {filepath}: {e.msg}",
            e.doc,
            e.pos
        )


def save_listings_to_json(filepath: str, listings: list[dict]) -> None:
    """
    Save listings to JSON file (overwrites existing).
    
    Args:
        filepath: Path to JSON file
        listings: List of listing dictionaries
    
    Returns:
        None
    
    Example:
        >>> save_listings_to_json("listings.json", [listing1, listing2])
    """
    path = Path(filepath)
    path.parent.mkdir(parents=True, exist_ok=True)
    
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(listings, f, indent=2, ensure_ascii=False)


def append_listing_to_json(filepath: str, listing: dict) -> None:
    """
    Append a single listing to JSON file.
    
    Args:
        filepath: Path to JSON file
        listing: Single listing dictionary
    
    Returns:
        None
    
    Example:
        >>> append_listing_to_json("listings.json", new_listing)
    """
    # Load existing listings
    listings = load_listings_from_json(filepath)
    
    # Add timestamp if not present
    if "added_at" not in listing:
        listing["added_at"] = datetime.now().isoformat()
    
    # Append new listing
    listings.append(listing)
    
    # Save back
    save_listings_to_json(filepath, listings)


def append_multiple_listings(filepath: str, listings: list[dict]) -> None:
    """
    Append multiple listings to JSON file.
    
    Args:
        filepath: Path to JSON file
        listings: List of listing dictionaries
    
    Returns:
        None
    """
    existing = load_listings_from_json(filepath)
    
    # Add timestamps
    for listing in listings:
        if "added_at" not in listing:
            listing["added_at"] = datetime.now().isoformat()
    
    # Combine and save
    all_listings = existing + listings
    save_listings_to_json(filepath, all_listings)


def get_listings_by_model(filepath: str, model: str) -> list[dict]:
    """
    Get all listings of specific iPhone model.
    
    Args:
        filepath: Path to JSON file
        model: iPhone model like "iPhone 15 Pro Max"
    
    Returns:
        List of matching listings
    
    Example:
        >>> listings = get_listings_by_model("listings.json", "iPhone 15 Pro")
    """
    all_listings = load_listings_from_json(filepath)
    return [l for l in all_listings if l.get("model") == model]


def clear_listings(filepath: str) -> None:
    """
    Clear all listings from file.
    
    Args:
        filepath: Path to JSON file
    
    Returns:
        None
    """
    save_listings_to_json(filepath, [])
