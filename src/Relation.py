"""
	This file is part of LOUIS
	LOUIS is free software: you can redistribute it and/or modify it under the terms of the GNU Affero General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version.
	LOUIS is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General Public License for more details
	
	You should have received a copy of the GNU Affero General Public License along with LOUIS. If not, see <https://www.gnu.org/licenses/>.
"""

from importlib import import_module


def _graph_module():
    """Return the Graph module without creating an import cycle at module load."""
    return import_module("Graph")


def _as_bool(value, default=False):
    """Coerce stored and JSON boolean representations into a bool."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y", "on")
    return default


def _clean_text(value):
    """Normalise an optional text field."""
    if value is None:
        return None
    text = str(value).strip().lower()
    return text or None


class Relation:
    """Represents a directed, weighted connection between two nodes.

    Relations are activating by default and inhibiting when ``negated`` is
    true. The relation name is always canonical. A relation may carry a text
    qualifier such as "friend of" in "Jan is a friend of Noah"; scalar data
    belongs on nodes, not here.
    """

    def __init__(self, subj: str, name: str, obj: str, weight: float = 0.5,
                 negated: bool = False, last_decayed: str | None = None,
                 value_type: str | None = None, value_text: str | None = None,
                 unit: str | None = None):
        """Initialise a Relation with a canonical type and optional qualifier."""
        relation_type = _graph_module().normalize_relation(name)
        if value_text is None and value_type is not None:
            value_text = value_type
            value_type = "text"
        self.subj = subj
        self.name = relation_type.value
        self.obj = obj
        self.weight = round(min(1.0, max(0.1, float(weight))), 4)
        self.negated = _as_bool(negated)
        self.last_decayed = last_decayed
        self.value_type = _clean_text(value_type) or ("text" if value_text else None)
        self.value_text = _clean_text(value_text)
        self.unit = _clean_text(unit)

    @staticmethod
    def fromJSON(json_dict: dict) -> 'Relation':
        """Create a Relation from new-format or legacy JSON data."""
        raw_name = json_dict.get("type") or json_dict.get("name") or "relates_to"
        raw_value = (
            json_dict.get("relation_value")
            if json_dict.get("relation_value") is not None
            else json_dict.get("value_text")
        )
        if raw_value is None:
            raw_value = json_dict.get("qualifier")
        if isinstance(raw_value, dict):
            fields = _graph_module().parse_value_spec(raw_value)
            value_type = fields["value_type"]
            value_text = fields["value_text"]
            unit = fields["unit"]
        else:
            value_type = json_dict.get("value_type")
            value_text = raw_value
            unit = json_dict.get("unit")
        return Relation(
            json_dict["subj"],
            raw_name,
            json_dict["obj"],
            json_dict.get("weight", 0.5),
            negated=json_dict.get("negated", False),
            last_decayed=json_dict.get("last_decayed"),
            value_type=value_type,
            value_text=value_text,
            unit=unit,
        )

    def toJSON(self) -> dict:
        """Serialise the relation with canonical and legacy-compatible fields."""
        return {
            "subj": self.subj,
            "name": self.name,
            "type": self.name,
            "obj": self.obj,
            "weight": self.weight,
            "negated": self.negated,
            "last_decayed": self.last_decayed,
            "relation_value": self.value_text,
            "value_type": self.value_type,
            "value_text": self.value_text,
            "unit": self.unit,
        }

    # --- Getters ---

    def get_subj(self) -> str:
        return self.subj

    def get_name(self) -> str:
        """Return the canonical relation string."""
        return self.name

    def get_type(self):
        """Return the RelationType enum member for this relation."""
        return _graph_module().RelationType(self.name)

    def get_obj(self) -> str:
        return self.obj

    def get_weight(self) -> float:
        return self.weight

    def get_negated(self) -> bool:
        return self.negated

    def get_value_type(self) -> str | None:
        return self.value_type

    def get_value_text(self) -> str | None:
        return self.value_text

    def get_unit(self) -> str | None:
        return self.unit

    def get_relation_value(self) -> str | None:
        """Return the qualifier attached to this relation."""
        return self.value_text

    # --- Setters ---

    def set_subj(self, subj: str) -> None:
        self.subj = subj

    def set_name(self, name: str) -> None:
        self.name = _graph_module().normalize_relation(name).value

    def set_obj(self, obj: str) -> None:
        self.obj = obj

    def set_weight(self, weight: float) -> None:
        """Set weight, clamped to [0.1, 1.0]."""
        self.weight = round(min(1.0, max(0.1, float(weight))), 4)

    def set_negated(self, negated: bool) -> None:
        self.negated = _as_bool(negated)

    def set_value(self, value_type: str | None, value_text: str | None,
                  unit: str | None = None) -> None:
        """Attach a text qualifier to this relation."""
        self.value_type = _clean_text(value_type) or ("text" if value_text else None)
        self.value_text = _clean_text(value_text)
        self.unit = _clean_text(unit)

    def set_relation_value(self, value_text: str | None) -> None:
        """Attach a plain-text qualifier to this relation."""
        self.set_value("text", value_text, None)

    def _display_value(self) -> str | None:
        """Return the relation qualifier in display form."""
        if self.value_text is None:
            return None
        label = str(self.value_text)
        if self.unit:
            label = f"{label}{self.unit}"
        return label

    def __str__(self) -> str:
        marker = "not " if self.negated else ""
        qualifier = self._display_value()
        suffix = f" (value: {qualifier})" if qualifier else ""
        return f"{self.subj} --[{marker}{self.name}{suffix}]--> {self.obj}"
