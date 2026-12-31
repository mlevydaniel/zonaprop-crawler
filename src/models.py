from dataclasses import dataclass, field
from typing import List, Optional
from datetime import date, datetime


@dataclass
class Listing:
    """
    Domain model representing a single real-estate listing on Zonaprop.

    The class starts with core attributes scraped from search result cards
    and is later enriched with additional details obtained from the listing
    detail page.
    """
    id: str
    date: date
    price: str
    currency: str
    expenses: Optional[str] = None
    location_address: Optional[str] = None
    location_area: Optional[str] = None
    features: List[str] = field(default_factory=list)
    description: Optional[str] = None
    url: Optional[str] = None
    total_area: Optional[str] = None
    covered_area: Optional[str] = None
    rooms: Optional[str] = None
    bathrooms: Optional[str] = None
    parking_spaces: Optional[str] = None
    bedrooms: Optional[str] = None
    age: Optional[str] = None
    publisher_name: Optional[str] = None
    publisher_id: Optional[str] = None
    publisher_url: Optional[str] = None
    title: Optional[str] = None
    photo_url: Optional[str] = None
    publication_date: Optional[str] = None
    publication_label: Optional[str] = None
    search_name: Optional[str] = None
    posting_type: Optional[str] = None
    property_type: Optional[str] = None

    def update_details(self, details: dict):
        """
        Update this listing in-place with information.

        Only attributes that already exist on `Listing` are set; unknown
        keys in `details` are ignored (a warning is printed).

        Args:
            details: Dictionary where keys correspond to attribute names
                on the `Listing` class and values contain the new data.
        """
        from src.utils import usable_address

        for key, value in details.items():
            if not hasattr(self, key):
                print(f"Warning: Attribute '{key}' not found in Listing class")
                continue
            if key == 'location_address':
                incoming = usable_address(value)
                current = usable_address(self.location_address)
                # Keep a real card address; never replace it with a placeholder
                # or a listing headline from the detail page.
                if incoming is None:
                    continue
                if current is not None:
                    continue
                setattr(self, key, incoming)
                continue
            setattr(self, key, value)

    def to_dict(self):
        """
        Convert the listing to a JSON-serializable dictionary.

        Private attributes and `None` values are omitted. Date values
        are converted to ISO 8601 string representation.

        Returns:
            A dictionary representation of the listing suitable for JSON.
        """
        result = {
            key: value for key, value in self.__dict__.items()
            if not key.startswith('_') and value is not None
        }
        for key, value in list(result.items()):
            if isinstance(value, (date, datetime)):
                result[key] = value.isoformat()
        return result
