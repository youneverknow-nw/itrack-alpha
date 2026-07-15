"""
Tests for file storage operations.
"""

import pytest
import json
from pathlib import Path
import tempfile
from src.scraper.storage import (
    load_listings_from_json,
    save_listings_to_json,
    append_listing_to_json,
    get_listings_by_model,
    clear_listings
)


class TestStorage:
    """Tests for JSON storage functions."""
    
    @pytest.fixture
    def temp_file(self):
        """Create temporary JSON file for testing."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
            temp_path = f.name
        yield temp_path
        # Cleanup
        Path(temp_path).unlink(missing_ok=True)
    
    def test_load_empty_file(self, temp_file):
        """Test loading from non-existent file."""
        result = load_listings_from_json(temp_file)
        assert result == []
    
    def test_save_and_load(self, temp_file):
        """Test saving and loading listings."""
        listings = [
            {"model": "iPhone 15 Pro", "capacity": "256GB", "price": 50000},
            {"model": "iPhone 15", "capacity": "128GB", "price": 40000}
        ]
        
        save_listings_to_json(temp_file, listings)
        loaded = load_listings_from_json(temp_file)
        
        assert len(loaded) == 2
        assert loaded[0]["model"] == "iPhone 15 Pro"
    
    def test_append_listing(self, temp_file):
        """Test appending single listing."""
        listing1 = {"model": "iPhone 15 Pro", "price": 50000}
        append_listing_to_json(temp_file, listing1)
        
        listing2 = {"model": "iPhone 14 Pro", "price": 40000}
        append_listing_to_json(temp_file, listing2)
        
        loaded = load_listings_from_json(temp_file)
        assert len(loaded) == 2
    
    def test_get_listings_by_model(self, temp_file):
        """Test filtering by model."""
        listings = [
            {"model": "iPhone 15 Pro", "price": 50000},
            {"model": "iPhone 15 Pro", "price": 52000},
            {"model": "iPhone 14 Pro", "price": 40000}
        ]
        save_listings_to_json(temp_file, listings)
        
        result = get_listings_by_model(temp_file, "iPhone 15 Pro")
        assert len(result) == 2
    
    def test_clear_listings(self, temp_file):
        """Test clearing all listings."""
        listings = [{"model": "iPhone 15", "price": 50000}]
        save_listings_to_json(temp_file, listings)
        
        clear_listings(temp_file)
        result = load_listings_from_json(temp_file)
        
        assert result == []


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
