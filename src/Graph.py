"""
	This file is part of LOUIS
	LOUIS is free software: you can redistribute it and/or modify it under the terms of the GNU Affero General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version.
	LOUIS is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General Public License for more details
	
	You should have received a copy of the GNU Affero General Public License along with LOUIS. If not, see <https://www.gnu.org/licenses/>.
"""

import json
import logging
import os
import re
import sqlite3
import spacy
import traceback
from enum import Enum
from threading import local
from Config import Config
from contextlib import contextmanager
from datetime import datetime
from InputLLM import InputLLM
from Node import Node
from Relation import Relation
from pyvis.network import Network


class RelationType(Enum):
    """Closed vocabulary for every relation in the graph."""

    IS_A = "is_a"
    HAS_PROPERTY = "has_property"
    HAS_PART = "has_part"
    CAUSES = "causes"
    SUPPORTS = "supports"
    OPPOSES = "opposes"
    BELONGS_TO = "belongs_to"
    USES = "uses"
    OCCURS_AT = "occurs_at"
    RELATES_TO = "relates_to"


RELATION_ALIASES = {
    "is_a": RelationType.IS_A,
    "is": RelationType.IS_A,
    "be": RelationType.IS_A,
    "is_of_type": RelationType.IS_A,
    "is_type_of": RelationType.IS_A,
    "must_be": RelationType.IS_A,
    "like": RelationType.IS_A,
    "stand_for": RelationType.IS_A,
    "is_named": RelationType.IS_A,
    "is_nicknamed": RelationType.IS_A,
    "is_addressed_as": RelationType.IS_A,

    "has": RelationType.HAS_PROPERTY,
    "have": RelationType.HAS_PROPERTY,
    "has_property": RelationType.HAS_PROPERTY,
    "possess": RelationType.HAS_PROPERTY,
    "own": RelationType.HAS_PROPERTY,
    "with": RelationType.HAS_PROPERTY,
    "be_possess_by": RelationType.HAS_PROPERTY,
    "have_name": RelationType.HAS_PROPERTY,
    "have_last_name": RelationType.HAS_PROPERTY,

    "contains": RelationType.HAS_PART,
    "include": RelationType.HAS_PART,
    "includes": RelationType.HAS_PART,
    "is_composed_of": RelationType.HAS_PART,
    "comprise": RelationType.HAS_PART,
    "is_part_of": RelationType.HAS_PART,
    "be_part_of": RelationType.HAS_PART,
    "contain": RelationType.HAS_PART,

    "causes": RelationType.CAUSES,
    "cause": RelationType.CAUSES,
    "depends_on": RelationType.CAUSES,
    "depend_on": RelationType.CAUSES,
    "condition_on": RelationType.CAUSES,
    "requires": RelationType.CAUSES,
    "needs": RelationType.CAUSES,

    "supports": RelationType.SUPPORTS,
    "support": RelationType.SUPPORTS,
    "evidence_for": RelationType.SUPPORTS,

    "opposes": RelationType.OPPOSES,
    "prevent": RelationType.OPPOSES,
    "avoid": RelationType.OPPOSES,
    "reject": RelationType.OPPOSES,
    "block": RelationType.OPPOSES,

    "belongs_to": RelationType.BELONGS_TO,
    "is_from": RelationType.BELONGS_TO,
    "originally_from": RelationType.BELONGS_TO,
    "is_of": RelationType.BELONGS_TO,
    "are_from": RelationType.BELONGS_TO,
    "is_born_of": RelationType.BELONGS_TO,
    "target_of": RelationType.BELONGS_TO,
    "is_for": RelationType.BELONGS_TO,

    "uses": RelationType.USES,
    "use": RelationType.USES,
    "via": RelationType.USES,
    "is_via": RelationType.USES,
    "apply_to": RelationType.USES,
    "integrate_with": RelationType.USES,
    "connects": RelationType.USES,

    "occurs_at": RelationType.OCCURS_AT,
    "occur": RelationType.OCCURS_AT,
    "occur_in": RelationType.OCCURS_AT,
    "occur_when": RelationType.OCCURS_AT,
    "is_on": RelationType.OCCURS_AT,
    "in": RelationType.OCCURS_AT,
    "on": RelationType.OCCURS_AT,
}

CANONICAL_RELATION_NAMES = {member.value for member in RelationType}

INTENT_FOLLOW_SETS = {
    "WHO": {RelationType.IS_A},
    "WHAT": {RelationType.HAS_PROPERTY, RelationType.IS_A},
    "WHY": {RelationType.CAUSES, RelationType.SUPPORTS, RelationType.OPPOSES},
    "WHY_NOT": {RelationType.CAUSES, RelationType.SUPPORTS, RelationType.OPPOSES},
    "HOW": {
        RelationType.IS_A, RelationType.HAS_PROPERTY, RelationType.CAUSES,
        RelationType.SUPPORTS, RelationType.OPPOSES, RelationType.USES,
        RelationType.RELATES_TO,
    },
    "WHERE": {RelationType.OCCURS_AT, RelationType.BELONGS_TO, RelationType.HAS_PART},
    "WHEN": {RelationType.OCCURS_AT, RelationType.BELONGS_TO, RelationType.HAS_PART},
    "RELATE": set(RelationType),
}

INTENT_DEPTH_CAPS = {
    "WHO": 2,
    "WHAT": 2,
    "WHY": 4,
    "WHY_NOT": 4,
    "HOW": 2,
    "WHERE": 3,
    "WHEN": 3,
    "RELATE": 2,
    "DEFAULT": 2,
}

VALUE_DURATION_UNITS = {
    "ms", "millisecond", "milliseconds", "s", "sec", "second", "seconds",
    "min", "minute", "minutes", "h", "hr", "hour", "hours", "d", "day", "days",
}

REQUIRED_RELATION_COLUMNS = {"type", "negated", "value_type", "value_text", "unit"}
REQUIRED_NODE_COLUMNS = {"value_type", "value_text", "unit"}


def normalize_relation(value, strip_negation: bool = False):
    """Normalise a legacy or canonical relation name into a RelationType."""
    if isinstance(value, RelationType):
        return value
    if value is None:
        return RelationType.RELATES_TO

    name = str(value).strip().lower().replace(" ", "_")
    name = re.sub(r"_+", "_", name).strip("_")

    if strip_negation:
        name = re.sub(r"^(not_|never_)", "", name)
        name = re.sub(r"(_not|_never|_removed)$", "", name)

    if name in CANONICAL_RELATION_NAMES:
        return RelationType(name)
    if name in RELATION_ALIASES:
        return RELATION_ALIASES[name]
    for alias in sorted(RELATION_ALIASES, key=len, reverse=True):
        if name.startswith(alias + "_"):
            return RELATION_ALIASES[alias]
    return RelationType.RELATES_TO


def relation_is_negated_name(name) -> bool:
    """Return true when a legacy relation name unambiguously encodes negation."""
    if not isinstance(name, str):
        return False
    lowered = name.strip().lower()
    return (
        "not_" in lowered
        or lowered.startswith("not_")
        or lowered.endswith("_not")
        or "never" in lowered
        or lowered.endswith("_removed")
    )


def parse_value_spec(value_spec):
    """Turn an LLM value field into node fields without dropping raw input."""
    if isinstance(value_spec, dict):
        value_text = value_spec.get("value_text", value_spec.get("text"))
        value_type = value_spec.get("value_type")
        unit = value_spec.get("unit")
        if value_text is None and "value" in value_spec:
            value_text = value_spec.get("value")
        if value_text is None:
            value_text = json.dumps(value_spec, sort_keys=True)
        return {
            "value_text": str(value_text),
            "value_type": str(value_type or "text").strip().lower(),
            "unit": (str(unit).strip().lower() if unit is not None else None),
        }

    raw = str(value_spec).strip()
    lowered = raw.lower()
    if lowered in ("true", "false"):
        return {"value_text": lowered, "value_type": "bool", "unit": None}

    match = re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*([a-zA-Z]+)?", raw)
    if match:
        number, unit = match.group(1), match.group(2)
        unit = unit.lower() if unit else None
        value_type = "duration" if unit in VALUE_DURATION_UNITS else "number"
        return {"value_text": number, "value_type": value_type, "unit": unit}

    if re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", raw):
        return {"value_text": raw, "value_type": "number", "unit": None}

    return {"value_text": raw, "value_type": "text", "unit": None}


class Singleton(type):
    _instances = {}

    def __call__(cls, *args, **kwargs):
        if cls not in cls._instances:
            cls._instances[cls] = super(Singleton, cls).__call__(*args, **kwargs)
        return cls._instances[cls]


class Graph(metaclass=Singleton):
    """The core memory graph — nodes, typed relations, activation, persistence.

    Ordering and precedence are out of scope for v2. Temporal context may be
    represented through OCCURS_AT nodes, but no dedicated PRECEDES type exists.
    """

    def __init__(self, name: str, logger: logging.Logger, config: Config):
        """Initialise the Graph with a name, logger, and configuration."""
        if hasattr(self, 'initialized'):
            return
        self.initialized = True

        self.name = name
        self.nodes = {}
        self.logger = logger
        self.config = config
        self.fired_nodes = []
        self.stack = set()
        self.threshold = 0.5
        self.hop_limit = 2
        self.nlp = spacy.load("en_core_web_sm")
        self.thread_local = local()

        self.setup_db()
        self.decay_relations()
        self.reduce_activation()

    def data_dir(self) -> str:
        """Return the XDG data directory used by LOUIS."""
        xdg_data_home = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
        return os.path.join(xdg_data_home, "louis")

    def db_path(self) -> str:
        """Return the SQLite graph database path."""
        return os.path.join(self.data_dir(), "graph.sqlite")

    def init_db(self):
        """Initialise the database connection and cursor for the current thread."""
        if not hasattr(self.thread_local, 'db'):
            os.makedirs(self.data_dir(), exist_ok=True)
            self.thread_local.db = sqlite3.connect(
                self.db_path(),
                check_same_thread=False,
                isolation_level=None
            )
            self.thread_local.cursor = self.thread_local.db.cursor()

    def close_db(self):
        """Close the database connection and cursor for the current thread."""
        if hasattr(self.thread_local, 'db'):
            self.thread_local.db.commit()
            self.thread_local.cursor.close()
            self.thread_local.db.close()
            del self.thread_local.db
            del self.thread_local.cursor

    @contextmanager
    def db_session(self):
        """Context manager for thread-safe database operations."""
        self.init_db()
        try:
            yield self.thread_local.cursor
            self.thread_local.db.commit()
        except Exception as e:
            self.thread_local.db.rollback()
            self.err(f"Database operation failed: {e}")
            raise
        finally:
            self.close_db()

    def log(self, text: str) -> None:
        """Log an informational debug message."""
        self.logger.debug(text)

    def warn(self, text: str) -> None:
        """Log a warning."""
        self.logger.warning(text)

    def err(self, text: str) -> None:
        """Log an error."""
        self.logger.error(text)

    def _table_columns(self, cursor, table: str) -> set[str]:
        return {row[1] for row in cursor.execute(f"PRAGMA table_info({table});").fetchall()}

    @staticmethod
    def _relation_value_fields(value_spec) -> dict:
        """Normalise a relation qualifier into value fields."""
        if value_spec is None:
            return {"value_type": None, "value_text": None, "unit": None}
        if isinstance(value_spec, dict):
            value_text = (
                value_spec.get("value_text")
                or value_spec.get("relation_value")
                or value_spec.get("qualifier")
                or value_spec.get("value")
            )
            if value_text is None:
                return {"value_type": None, "value_text": None, "unit": None}
            return {
                "value_type": str(value_spec.get("value_type") or "text").strip().lower(),
                "value_text": str(value_text).strip().lower(),
                "unit": (str(value_spec.get("unit")).strip().lower()
                         if value_spec.get("unit") is not None else None),
            }
        text = str(value_spec).strip().lower()
        return {"value_type": "text", "value_text": text or None, "unit": None}

    def set_relation_value(self, rel: Relation, value_spec) -> Relation:
        """Persist a descriptive qualifier on a relation."""
        fields = self._relation_value_fields(value_spec)
        if fields["value_text"] is None:
            return rel
        rel.set_value(fields["value_type"], fields["value_text"], fields["unit"])
        with self.db_session() as cursor:
            cursor.execute(
                """UPDATE relations
                   SET value_type = ?, value_text = ?, unit = ?
                   WHERE subj == ? AND type == ? AND obj == ? AND negated == ?;""",
                (rel.get_value_type(), rel.get_value_text(), rel.get_unit(),
                 rel.get_subj(), rel.get_name(), rel.get_obj(), int(rel.get_negated())),
            )
        for node_name in (rel.get_subj(), rel.get_obj()):
            for existing in self.get_node(node_name).get_relations():
                if self._relation_identity(existing) == self._relation_identity(rel):
                    existing.set_value(rel.get_value_type(), rel.get_value_text(), rel.get_unit())
        return rel

    def setup_db(self):
        """Create a v2 schema and refuse to run against an unmigrated v1 DB."""
        with self.db_session() as cursor:
            cursor.execute("""CREATE TABLE IF NOT EXISTS nodes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name VARCHAR(100) NOT NULL,
                activation DOUBLE NOT NULL,
                value_type VARCHAR(20),
                value_text TEXT,
                unit VARCHAR(20)
            );""")
            cursor.execute("""CREATE TABLE IF NOT EXISTS relations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subj VARCHAR(100) NOT NULL,
                name VARCHAR(100) NOT NULL,
                type VARCHAR(30) NOT NULL DEFAULT 'relates_to',
                obj VARCHAR(100) NOT NULL,
                weight DOUBLE NOT NULL,
                last_decayed VARCHAR(20),
                negated BOOLEAN NOT NULL DEFAULT 0,
                value_type VARCHAR(20),
                value_text TEXT,
                unit VARCHAR(20)
            );""")

            relation_columns = self._table_columns(cursor, "relations")
            node_columns = self._table_columns(cursor, "nodes")
            missing_relation_columns = REQUIRED_RELATION_COLUMNS - relation_columns
            missing_node_columns = REQUIRED_NODE_COLUMNS - node_columns
            if missing_relation_columns or missing_node_columns:
                raise RuntimeError(
                    "Graph schema is not migrated. Run `louis graph migrate --dry-run`, "
                    "review the report, then run `louis graph migrate --execute`."
                )

    def get_parent_node(self, node: Node) -> Node | None:
        """Walk the direct is_a relation to find the parent node."""
        with self.db_session() as cursor:
            results = cursor.execute(
                "SELECT obj FROM relations WHERE type == ? AND subj == ?;",
                (RelationType.IS_A.value, node.get_name())
            ).fetchall()

        for row in results:
            return self.get_node(row[0])
        return None

    def ensure_nodes(self) -> None:
        """Ensure all nodes referenced in relations exist in the nodes table."""
        with self.db_session() as cursor:
            cursor.execute("""
                SELECT DISTINCT subj AS node_name FROM relations
                LEFT JOIN nodes ON relations.subj = nodes.name
                UNION
                SELECT DISTINCT obj AS node_name FROM relations
                LEFT JOIN nodes ON relations.obj = nodes.name
            """)
            nodes = [row[0] for row in cursor.fetchall()]

        for node_name in nodes:
            self.log(f"Loading node: {node_name}")
            self.get_node(node_name)

    def _is_value_node_name(self, name: str) -> bool:
        """Return true when a stored node is a typed value node."""
        with self.db_session() as cursor:
            row = cursor.execute(
                "SELECT value_type, value_text FROM nodes WHERE name == ?;", (name,)
            ).fetchone()
        return bool(row and (row[0] is not None or row[1] is not None))

    def get_inherited_relations(self, node: Node) -> list[Relation]:
        """Walk the is_a chain and collect inherited relations with 0.8 discount.

        Positive HAS_PROPERTY edges inherit child-to-parent. Negated properties
        inherit only through the same is_a-parent walk; standalone negations
        and non-property relations remain local. Exact value-node properties
        are never inherited.
        """
        inherited_relations = []
        hop = 1
        current = node
        visited = {node.get_name()}

        while current:
            parent = self.get_parent_node(current)
            if parent is None or parent.get_name() in visited:
                break
            visited.add(parent.get_name())
            discount = 0.8 ** hop

            for rel in self.get_direct_relations(parent):
                rel_type = rel.get_type()
                if rel_type == RelationType.IS_A:
                    continue
                if rel_type != RelationType.HAS_PROPERTY:
                    continue
                if self._is_value_node_name(rel.get_obj()):
                    continue

                inherited_relations.append(Relation(
                    rel.get_subj(), rel.get_name(), rel.get_obj(),
                    round(rel.get_weight() * discount, 4),
                    negated=rel.get_negated(),
                ))

            current = parent
            hop += 1

        return inherited_relations

    def get_node(self, name: str) -> Node:
        """Retrieve a node by name, creating it if it doesn't exist."""
        if name in self.nodes:
            return self.nodes[name]

        with self.db_session() as cursor:
            query_result = cursor.execute(
                "SELECT name, activation, value_type, value_text, unit FROM nodes WHERE name == ?;",
                (name,)
            ).fetchone()

        if query_result is not None:
            node = Node.fromJSON({
                "name": query_result[0], "activation": query_result[1],
                "relations": [], "value_type": query_result[2],
                "value_text": query_result[3], "unit": query_result[4],
            })
            self.nodes[name] = node
            return node

        self.log(f"Node '{name}' not found, creating new node.")
        return self.add_node(name)

    def add_node(self, name: str, value_type: str | None = None,
                 value_text: str | None = None, unit: str | None = None) -> Node:
        """Create a new node, optionally as a typed value node, and persist it."""
        name = str(name).strip().lower()
        if name in self.nodes:
            node = self.nodes[name]
            if value_text is not None or value_type is not None:
                node.set_value(value_type, value_text, unit)
                with self.db_session() as cursor:
                    cursor.execute(
                        "UPDATE nodes SET value_type = ?, value_text = ?, unit = ? WHERE name == ?;",
                        (value_type, value_text, unit, name)
                    )
            return node

        node = Node(name, 0.0, [], value_type, value_text, unit)
        self.nodes[name] = node
        with self.db_session() as cursor:
            cursor.execute(
                "INSERT INTO nodes (name, activation, value_type, value_text, unit) VALUES (?, ?, ?, ?, ?);",
                (name, 0.0, value_type, value_text, unit)
            )
        return node

    def decay_relations(self) -> None:
        """Apply exponential decay to all relation weights."""
        with self.db_session() as cursor:
            cursor.execute("UPDATE relations SET weight = weight * POW(0.999, julianday('now') - julianday(COALESCE(DATETIME(last_decayed), 'now'))), last_decayed = datetime('now');")

    def reduce_activation(self) -> None:
        """Dampen all node activations to 50% of their current value."""
        with self.db_session() as cursor:
            cursor.execute("UPDATE nodes SET activation = activation * 0.5;")

    def _relation_identity(self, rel: Relation) -> tuple:
        return (rel.get_subj(), rel.get_name(), rel.get_obj(), rel.get_negated())

    def _matching_relation_clause(self, rel: Relation) -> tuple[str, tuple]:
        return (
            "subj == ? AND type == ? AND obj == ? AND negated == ?",
            (rel.get_subj(), rel.get_name(), rel.get_obj(), int(rel.get_negated()))
        )

    def save_relation(self, rel: Relation) -> None:
        """Persist a relation's weight and sync the source node's memory list."""
        try:
            clause, params = self._matching_relation_clause(rel)
            with self.db_session() as cursor:
                cursor.execute(
                    f"UPDATE relations SET weight = ? WHERE {clause};",
                    (rel.get_weight(), *params)
                )

            for node_name in (rel.get_subj(), rel.get_obj()):
                node = self.get_node(node_name)
                for existing in node.get_relations():
                    if self._relation_identity(existing) == self._relation_identity(rel):
                        existing.set_weight(rel.get_weight())
                        break
            self.save_node(rel.get_subj())
            self.save_node(rel.get_obj())
        except Exception as e:
            self.err(f"Failed to save relation {rel.get_name()} ({rel.get_subj()} -> {rel.get_obj()}): {e}")

    def save_relations_batch(self, relations: list[Relation]) -> None:
        """Persist a list of relation weights in one database session."""
        if not relations:
            return
        with self.db_session() as cursor:
            try:
                for rel in relations:
                    clause, params = self._matching_relation_clause(rel)
                    cursor.execute(
                        f"UPDATE relations SET weight = ? WHERE {clause};",
                        (rel.get_weight(), *params)
                    )
            except Exception as e:
                self.err(f"Failed to save relations batch: {e}")
                raise

    def save_nodes_batch(self, node_names: list[str]) -> None:
        """Persist a list of node activations in one database session."""
        if not node_names:
            return
        with self.db_session() as cursor:
            try:
                for name in node_names:
                    node = self.get_node(name)
                    cursor.execute(
                        "UPDATE nodes SET activation = ? WHERE name == ?;",
                        (node.get_activation(), node.get_name())
                    )
            except Exception as e:
                self.err(f"Failed to save nodes batch: {e}")
                raise

    def save_node(self, name: str) -> None:
        """Write a node's state to the database."""
        try:
            node = self.get_node(name)
            with self.db_session() as cursor:
                cursor.execute(
                    "UPDATE nodes SET activation = ? WHERE name == ?;",
                    (node.get_activation(), node.get_name())
                )
        except Exception as e:
            self.err(f"Unexpected error while writing node '{name}': {e}")

    def get_relation_by_id(self, relation_id: int) -> Relation:
        """Retrieve a relation by its database ID."""
        with self.db_session() as cursor:
            raw = cursor.execute(
                "SELECT subj, type, name, obj, weight, negated, last_decayed, value_type, value_text, unit FROM relations WHERE id == ?;",
                (relation_id,)
            ).fetchone()

        if raw is None:
            raise ValueError(f"Relation with id {relation_id} not found.")
        return Relation.fromJSON({
            "subj": raw[0], "type": raw[1], "name": raw[2], "obj": raw[3],
            "weight": raw[4], "negated": raw[5], "last_decayed": raw[6],
            "value_type": raw[7], "value_text": raw[8], "unit": raw[9],
        })

    def get_direct_relations(self, node: Node) -> list[Relation]:
        """Return only direct relations for a node from the database."""
        name = node.get_name()
        with self.db_session() as cursor:
            results = cursor.execute(
                "SELECT id FROM relations WHERE subj == ? OR obj == ? ORDER BY weight DESC;",
                (name, name)
            ).fetchall()
        return [self.get_relation_by_id(row[0]) for row in results]

    def get_relations(self, node: Node) -> list[Relation]:
        """Return all relations for a node — direct and inherited."""
        rels = self.get_direct_relations(node)
        rels.extend(self.get_inherited_relations(node))
        return rels

    def add_relation(self, subj: str, relation: str, obj: str,
                     negated: bool = False, value_spec=None) -> Relation:
        """Create or reuse a typed relation between two nodes and persist it."""
        subj = str(subj).strip().lower()
        obj = str(obj).strip().lower()
        relation_type = normalize_relation(relation)
        negated = bool(negated)
        value_fields = self._relation_value_fields(value_spec)

        self.get_node(subj)
        self.get_node(obj)

        with self.db_session() as cursor:
            row = cursor.execute(
                "SELECT id FROM relations WHERE subj = ? AND type == ? AND obj == ? AND negated == ?;",
                (subj, relation_type.value, obj, int(negated))
            ).fetchone()
            if row is None:
                cursor.execute(
                    """INSERT INTO relations
                       (subj, name, type, obj, weight, last_decayed, negated,
                        value_type, value_text, unit)
                       VALUES (?, ?, ?, ?, ?, DATETIME('now'), ?, ?, ?, ?);""",
                    (subj, relation_type.value, relation_type.value,
                     obj, 0.5, int(negated), value_fields["value_type"],
                     value_fields["value_text"], value_fields["unit"])
                )
                relation_id = cursor.lastrowid
            else:
                relation_id = row[0]

        rel = self.get_relation_by_id(relation_id)
        if value_fields["value_text"] and not rel.get_value_text():
            with self.db_session() as cursor:
                cursor.execute(
                    """UPDATE relations
                       SET value_type = ?, value_text = ?, unit = ?
                       WHERE id == ?;""",
                    (value_fields["value_type"], value_fields["value_text"],
                     value_fields["unit"], relation_id),
                )
            rel = self.get_relation_by_id(relation_id)
        for node_name in (subj, obj):
            node = self.get_node(node_name)
            if not any(self._relation_identity(existing) == self._relation_identity(rel)
                       for existing in node.get_relations()):
                node.add_relation(rel)
        return rel

    def feed_value(self, subject_node: str, value_spec) -> Relation:
        """Create a typed value node and a HAS_PROPERTY edge to it."""
        fields = parse_value_spec(value_spec)
        value_text = fields["value_text"].strip().lower()
        name = f"value:{fields['value_type']}:{value_text}"
        if fields["unit"]:
            name = f"{name}:{fields['unit']}"

        value_node = self.add_node(
            name,
            value_type=fields["value_type"],
            value_text=value_text,
            unit=fields["unit"],
        )
        property_node = str(subject_node).strip().lower()
        self.get_node(property_node)
        return self.add_relation(
            property_node, RelationType.HAS_PROPERTY.value, value_node.get_name()
        )

    def _follow_set(self, intent: str) -> set[RelationType]:
        return INTENT_FOLLOW_SETS.get(intent, set(RelationType))

    def _depth_cap(self, intent: str) -> int:
        return INTENT_DEPTH_CAPS.get(intent, self.hop_limit)

    def _weak_edge_allowed(self, intent: str, rel: Relation, hop: int,
                           weak_depth: int) -> bool:
        if rel.get_type() != RelationType.RELATES_TO:
            return True
        if intent == "RELATE":
            return weak_depth < 1 and hop < self._depth_cap(intent)
        if intent in ("HOW", "DEFAULT"):
            return weak_depth < 1
        return False

    def add_activation(self, name: str, activation_amount: float,
                       erase: bool = True, intent: str = "DEFAULT"):
        """Spread activation through the graph using intent-specific rules."""
        self.log(f"Activating {name}")
        if erase:
            self.stack = set()

        self.stack.add((name, activation_amount, 0, 0))
        processed_nodes = set()
        activated_nodes = set()
        relations_to_save = []
        depth_cap = self._depth_cap(intent)
        follow_set = self._follow_set(intent)

        while self.stack:
            current_name, current_act, current_hop, weak_depth = self.stack.pop()

            if current_hop > depth_cap:
                self.log("Max hop limit reached. Skipping node")
                continue
            if current_name in processed_nodes:
                self.log("Node already processed")
                continue
            processed_nodes.add(current_name)
            activated_nodes.add(current_name)

            node = self.get_node(current_name)
            node.set_activation(node.get_activation() + current_act)
            self.log(f"Activation: {node.get_activation()}")

            if node.is_value_node():
                continue
            if node.get_activation() < self.threshold:
                continue

            self.direct_keys = {
                self._relation_identity(rel) for rel in self.get_direct_relations(node)
            }
            self.seen_relations = set()

            relations = self.get_relations(node)
            relations.sort(key=lambda rel: (
                rel.get_type() == RelationType.RELATES_TO,
                -rel.get_weight(),
            ))

            for rel in relations:
                rel_type = rel.get_type()
                if rel_type not in follow_set:
                    continue
                if intent == "WHY_NOT" and not rel.get_negated():
                    continue
                if not self._weak_edge_allowed(intent, rel, current_hop, weak_depth):
                    continue
                self.strengthen_relation(
                    node, rel, current_hop, weak_depth, relations_to_save, activated_nodes
                )

        if relations_to_save:
            self.save_relations_batch(relations_to_save)
        if activated_nodes:
            self.save_nodes_batch(list(activated_nodes))

    def strengthen_relation(self, node: Node, rel: Relation, current_hop: int,
                            weak_depth: int, relations_to_save: list,
                            activated_nodes: set) -> None:
        """Propagate or inhibit activation through a relation."""
        self.log(f"Strengthening {str(rel)}")

        rel_key = self._relation_identity(rel)
        if rel_key in self.seen_relations:
            return
        self.seen_relations.add(rel_key)

        is_inherited = rel_key not in self.direct_keys
        target_name = rel.get_obj() if rel.get_subj() == node.get_name() else rel.get_subj()
        target = self.get_node(target_name)
        propagation = round(node.get_activation() * rel.get_weight(), 4)

        if rel.get_negated():
            if target.get_activation() < self.threshold:
                return
            propagation = -propagation
            target.set_activation(target.get_activation() + propagation)
            activated_nodes.add(target_name)
            self.log(f"Inhibited {target_name}: {propagation}")
        else:
            self.log(f"Propagating activation to {target_name}: {propagation}")
            next_weak_depth = weak_depth + 1 if rel.get_type() == RelationType.RELATES_TO else 0
            self.stack.add((target_name, propagation, current_hop + 1, next_weak_depth))

        if not is_inherited:
            target_new_act = target.get_activation() + (0 if rel.get_negated() else propagation)
            strengthened = target_new_act >= self.threshold
            factor = 1.005 if strengthened else 0.995
            rel.set_weight(rel.get_weight() * factor)
            relations_to_save.append(rel)

    def get_output(self, limit: int = 10, include_value_nodes: bool = True) -> list[Node]:
        """Return the most activated nodes above threshold, ties broken by name."""
        sql = "SELECT name FROM nodes WHERE activation >= ? "
        params = [self.threshold]
        if not include_value_nodes:
            sql += "AND name NOT LIKE 'value:%' "
        sql += "ORDER BY activation DESC, name ASC LIMIT ?;"
        params.append(max(0, int(limit)))
        with self.db_session() as cursor:
            rows = cursor.execute(sql, tuple(params)).fetchall()
        return [self.get_node(row[0]) for row in rows]

    def clear_activation(self) -> None:
        """Reset all node activations to zero in memory and storage."""
        with self.db_session() as cursor:
            cursor.execute("UPDATE nodes SET activation = 0.0;")
        for node in self.nodes.values():
            node.set_activation(0.0)
        self.stack = set()
        self.fired_nodes = []

    def feed_input(self, subj: str, rel: str, obj: str,
                   intent: str = "DEFAULT", negated: bool = False,
                   relation_value=None) -> None:
        """Feed a single normalised triple into the graph."""
        subj = str(subj).lower().strip()
        obj = str(obj).lower().strip()
        relation_type = normalize_relation(rel)

        self.stack.add((subj, 1.0, 0, 0))
        self.add_activation(obj, 1.0, False, intent)

        self.add_relation(
            subj, relation_type.value, obj,
            negated=negated, value_spec=relation_value
        )

        relation = self.get_direct_relations(self.get_node(subj))
        matching = [
            item for item in relation
            if self._relation_identity(item) == (
                subj, relation_type.value, obj, bool(negated)
            )
        ]
        if matching:
            relations_to_save = []
            self.strengthen_relation(
                self.get_node(subj), matching[0], 0, 0, relations_to_save, set()
            )
            if relations_to_save:
                self.save_relations_batch(relations_to_save)

    def parse_json(self, data: str) -> int:
        """Parse schema-constrained InputLLM output and feed it into the graph."""
        self.log(data)
        try:
            parsed = json.loads(data)
            if isinstance(parsed, dict):
                parsed = parsed.get("triples", [parsed])
            if not isinstance(parsed, list):
                raise ValueError("InputLLM output must be a list or an object with 'triples'.")

            for entry in parsed:
                if not isinstance(entry, dict):
                    self.warn("Skipping non-object triple in InputLLM output.")
                    continue

                subject = str(entry.get("subject", "")).strip().lower()
                obj = str(entry.get("object", "")).strip().lower()
                raw_relation = str(entry.get("relation", "")).strip().lower()
                if not subject or not obj:
                    self.warn("Skipping triple with an empty subject or object.")
                    continue

                relation_type = normalize_relation(raw_relation)
                if raw_relation not in CANONICAL_RELATION_NAMES:
                    self.warn(
                        f"Unknown relation '{raw_relation}' normalised to "
                        f"{relation_type.value}."
                    )

                negated = entry.get("negated", False)
                if not isinstance(negated, bool):
                    self.warn(f"Invalid negated field {negated!r}; defaulting to false.")
                    negated = False

                relation_value = (
                    entry.get("relation_value")
                    if entry.get("relation_value") is not None
                    else entry.get("qualifier")
                )
                if relation_value is None and "value" in entry:
                    legacy_value = entry.get("value")
                    if isinstance(legacy_value, dict):
                        if legacy_value.get("target") == "node" or "unit" in legacy_value:
                            relation_value = None
                        else:
                            relation_value = legacy_value
                    else:
                        relation_value = legacy_value

                node_value = (
                    entry.get("node_value")
                    if "node_value" in entry
                    else None
                )
                self.feed_input(
                    subject, relation_type.value, obj, negated=negated,
                    relation_value=relation_value,
                )
                if node_value is not None:
                    self.set_node_value(obj, node_value)

        except Exception as e:
            self.err(f"Failed to parse JSON - {e}\n{traceback.format_exc()}")
            return -1
        return 0

    def generate_graph_view(self):
        net = Network(height="900px", width="100%", directed=True,
                      bgcolor="#222222", font_color="white",
                      select_menu=False, filter_menu=False)

        with self.db_session() as cursor:
            nodes = cursor.execute(
                """SELECT DISTINCT subj AS node_name FROM relations
                LEFT JOIN nodes ON relations.subj = nodes.name
                UNION
                SELECT DISTINCT obj AS node_name FROM relations
                LEFT JOIN nodes ON relations.obj = nodes.name;"""
            ).fetchall()
            edges = cursor.execute(
                """SELECT e.subj, e.type, e.obj, e.weight, e.negated
                   FROM relations e
                   WHERE e.subj IN (SELECT name FROM nodes ORDER BY activation DESC)
                   AND e.obj IN (SELECT name FROM nodes ORDER BY activation DESC)"""
            ).fetchall()

        for name in [row[0] for row in nodes]:
            net.add_node(name, label=name, title=name)
        for src, relation, tgt, weight, negated in edges:
            label = f"{'not ' if negated else ''}{relation}"
            net.add_edge(src, tgt, label=label, title=f"weight: {weight:.3f}")

        os.makedirs(self.data_dir(), exist_ok=True)
        net.save_graph(os.path.join(self.data_dir(), "graph.html"))

    def parse_intent(self, q: str) -> str:
        ql = q.lower()
        if "why not" in ql or "why does" in ql and "fail" in ql:
            return "WHY_NOT"
        if "who is" in ql:
            return "WHO"
        if "what is" in ql or "define" in ql:
            return "WHAT"
        if "where" in ql:
            return "WHERE"
        if "when" in ql:
            return "WHEN"
        if ql.startswith("why"):
            return "WHY"
        if ql.startswith("how"):
            return "HOW"
        if "related" in ql or "relation" in ql:
            return "RELATE"
        return "DEFAULT"

    def query(self, text: str, intent: str = None, reset_activation: bool = True):
        """Activate relevant nodes and return their names."""
        text = text.lower()
        if intent is None:
            intent = self.parse_intent(text)
        nodes = self.parse_nodes(text) or [text]
        nodes = [node.replace(' ', '_') for node in nodes]
        self.log(f"Detected {intent} intent.")
        if not nodes:
            return []

        if reset_activation:
            self.clear_activation()

        for node in nodes[1:]:
            self.stack.add((node, 1.0, 0, 0))
        self.add_activation(nodes[0], 1.0, False, intent)
        self.generate_graph_view()
        return nodes

    def parse_nodes(self, text: str) -> list[str]:
        text = text.lower()
        doc = self.nlp(text)
        nodes = []
        names = []
        for chunk in doc.noun_chunks:
            names.extend([
                token.text if token.ent_type_ or token.pos_ in ("PROPN", "NOUN")
                else token.lemma_ for token in doc
            ])
        with self.db_session() as cursor:
            for word in names:
                for node in cursor.execute(
                    "SELECT name FROM nodes WHERE name == ?;", (word,)
                ).fetchall():
                    nodes.append(node[0])
        return nodes

    def write(self, text: str):
        text = text.lower()
        doc = self.nlp(text)
        for sentence in doc.sents:
            self.log(f"Processing sentence '{sentence.text}'")
            nodes = []
            for token in sentence:
                if token.ent_type_:
                    nodes.append(token.text)
                else:
                    nodes.append(token.lemma_ if token.pos_ not in ("PROPN", "NOUN") else token.text)

            json_data = InputLLM(
                self.config.get_value("graph-model"),
                self.config.get_value("api_key"),
                self.config.get_value("base_url"),
                config=self.config,
            ).send(
                f"Source Text: {sentence}\nLemmatized words: {nodes}",
                allowed_tokens=sorted({str(token).strip().lower() for token in nodes if str(token).strip()}),
            )
            self.log(f"Extracted relations: {json_data}")
            self.parse_json(json_data)
        self.generate_graph_view()

    @staticmethod
    def _node_value_label(node: Node) -> str | None:
        """Return the scalar value carried by a node."""
        if node.get_value_text() is None:
            return None
        label = node.get_value_text()
        if node.get_unit():
            label = f"{label}{node.get_unit()}"
        return label

    @staticmethod
    def _value_display(fields: dict) -> str | None:
        """Return the display form of a node or relation value."""
        text = fields.get("value_text")
        if text is None:
            return None
        label = str(text)
        unit = fields.get("unit")
        if unit:
            label = f"{label}{unit}"
        return label

    @staticmethod
    def _relation_value_display(rel: Relation) -> str | None:
        """Return the descriptive qualifier carried by a relation."""
        return Graph._value_display({
            "value_text": rel.get_value_text(),
            "unit": rel.get_unit(),
        })

    def set_node_value(self, node_name: str, value_spec) -> None:
        """Attach scalar value fields directly to a named node."""
        fields = parse_value_spec(value_spec)
        name = str(node_name).strip().lower()
        node = self.get_node(name)
        node.set_value(fields["value_type"], fields["value_text"], fields["unit"])
        with self.db_session() as cursor:
            cursor.execute(
                "UPDATE nodes SET value_type = ?, value_text = ?, unit = ? WHERE name == ?;",
                (fields["value_type"], fields["value_text"], fields["unit"], name),
            )

    def feed_value(self, subject_node: str, value_spec) -> Relation:
        """Create a legacy terminal value node for explicit compatibility calls."""
        fields = parse_value_spec(value_spec)
        value_text = fields["value_text"].strip().lower()
        name = f"value:{fields['value_type']}:{value_text}"
        if fields["unit"]:
            name = f"{name}:{fields['unit']}"
        value_node = self.add_node(
            name,
            value_type=fields["value_type"],
            value_text=value_text,
            unit=fields["unit"],
        )
        property_node = str(subject_node).strip().lower()
        self.get_node(property_node)
        return self.add_relation(
            property_node, RelationType.HAS_PROPERTY.value, value_node.get_name()
        )

    def generate_context(self, limit: int = 10) -> str:
        """Return readable memory context with node and relation values."""
        seed_nodes = self.get_output(limit, include_value_nodes=False)
        output_nodes = seed_nodes
        output_relations = []
        seen_relations = set()
        for node in seed_nodes:
            relations = sorted(
                self.get_relations(node),
                key=lambda rel: (
                    rel.get_type() == RelationType.RELATES_TO,
                    -rel.get_weight(),
                    rel.get_subj(),
                    rel.get_name(),
                    rel.get_obj(),
                ),
            )
            for rel in relations:
                rel_text = str(rel)
                if rel_text in seen_relations or not rel.get_weight():
                    continue
                seen_relations.add(rel_text)
                output_relations.append(rel_text)
                if len(output_relations) >= limit:
                    break
            if len(output_relations) >= limit:
                break

        node_labels = []
        for node in output_nodes:
            label = node.get_name()
            value = self._node_value_label(node)
            if value is not None:
                label = f"{label} ({value})"
            node_labels.append(label)

        context = (
            f"Nodes: {node_labels}\n"
            f"Relations: {output_relations}\n"
        )
        self.log(context)
        return context

    def delete_relation(self, subj, name, obj, negated=None):
        """Delete a relation and report whether one was removed."""
        subj = str(subj).strip().lower()
        obj = str(obj).strip().lower()
        relation_type = normalize_relation(name)
        clause = "subj == ? AND type == ? AND obj == ?"
        params = [subj, relation_type.value, obj]
        if negated is not None:
            clause += " AND negated == ?"
            params.append(int(bool(negated)))

        with self.db_session() as cursor:
            cursor.execute(f"DELETE FROM relations WHERE {clause};", tuple(params))
            deleted = cursor.rowcount > 0

        for node_name in (subj, obj):
            node = self.nodes.get(node_name)
            if node is None:
                continue
            node.relations = [
                rel for rel in node.get_relations()
                if not (
                    rel.get_subj() == subj
                    and rel.get_name() == relation_type.value
                    and rel.get_obj() == obj
                    and (negated is None or rel.get_negated() == bool(negated))
                )
            ]
        return deleted

    def delete_node(self, name):
        """Delete a node and all its relations from the graph."""
        name = str(name).strip().lower()
        with self.db_session() as cursor:
            cursor.execute("DELETE FROM nodes WHERE name == ?;", (name,))
            deleted = cursor.rowcount > 0
            cursor.execute("DELETE FROM relations WHERE subj == ? OR obj == ?;", (name, name))

        self.nodes.pop(name, None)
        for node in self.nodes.values():
            node.relations = [
                rel for rel in node.get_relations()
                if rel.get_subj() != name and rel.get_obj() != name
            ]
        return deleted

    def does_node_exist(self, node):
        """Check whether a node exists in the graph."""
        node = str(node).strip().lower()
        with self.db_session() as cursor:
            return cursor.execute(
                "SELECT 1 FROM nodes WHERE name == ? LIMIT 1;", (node,)
            ).fetchone() is not None
