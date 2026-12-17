"""
	This file is part of LOUIS
    LOUIS is free software: you can redistribute it and/or modify it under the terms of the GNU Affero General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version.
    LOUIS is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General Public License for more details.
    You should have received a copy of the GNU Affero General Public License along with LOUIS. If not, see <https://www.gnu.org/licenses/>.
	"""

from Relation import Relation


class Node:
    """Represents a conceptual or value node in the knowledge graph.

    Each node has activation energy and a list of relations. Value nodes are
    terminal: traversal reaches them but does not spread onward from them.
    """

    def __init__(self, name: str, activation: float = 0.0,
                 relations: list = None, value_type: str | None = None,
                 value_text: str | None = None, unit: str | None = None):
        """Initialise a Node, optionally as a typed value node."""
        self.name = name
        self.activation = activation
        self.relations = relations if relations is not None else []
        self.value_type = value_type
        self.value_text = value_text
        self.unit = unit

    @staticmethod
    def fromJSON(json_dict: dict) -> 'Node':
        """Create a Node from new-format or legacy JSON data."""
        return Node(
            json_dict["name"],
            json_dict.get("activation", 0.0),
            json_dict.get("relations", []),
            value_type=json_dict.get("value_type"),
            value_text=json_dict.get("value_text"),
            unit=json_dict.get("unit"),
        )

    def toJSON(self) -> dict:
        """Serialise the node including value fields."""
        return {
            "name": self.name,
            "activation": self.activation,
            "relations": [rel.toJSON() if hasattr(rel, "toJSON") else rel
                          for rel in self.relations],
            "value_type": self.value_type,
            "value_text": self.value_text,
            "unit": self.unit,
        }

    # --- Setters ---

    def set_name(self, name: str) -> None:
        self.name = name

    def set_activation(self, activation: float) -> None:
        """Set activation, clamped to [0.0, 1.0]."""
        self.activation = round(min(1.0, max(0.0, float(activation))), 4)

    def set_value(self, value_type: str | None, value_text: str | None,
                  unit: str | None = None) -> None:
        """Attach scalar value data to this node."""
        self.value_type = value_type
        self.value_text = value_text
        self.unit = unit

    # --- Getters ---

    def get_name(self) -> str:
        return self.name

    def get_relations(self) -> list[Relation]:
        return self.relations

    def get_activation(self) -> float:
        return self.activation

    def get_value_type(self) -> str | None:
        return self.value_type

    def get_value_text(self) -> str | None:
        return self.value_text

    def get_unit(self) -> str | None:
        return self.unit

    def is_value_node(self) -> bool:
        """Return true only for legacy terminal value nodes.

        Ordinary concept nodes may carry scalar data; that does not make them
        terminal value nodes.
        """
        return str(self.name).startswith("value:")

    def add_relation(self, rel: Relation) -> None:
        """Append a relation to this node's list."""
        self.relations.append(rel)

    def _display_value(self) -> str | None:
        """Return the node value in display form."""
        if self.value_text is None:
            return None
        label = str(self.value_text)
        if self.unit:
            label = f"{label}{self.unit}"
        return label

    def __str__(self) -> str:
        value = self._display_value()
        return f"{self.name} ({value})" if value else f"{self.name}"
