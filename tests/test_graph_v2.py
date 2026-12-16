import json
import logging
import os
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

from Graph import Graph, RelationType, normalize_relation  # noqa: E402
from migrate_graph import migrate  # noqa: E402
from Node import Node  # noqa: E402
from Relation import Relation  # noqa: E402


class FakeConfig:
    def get_value(self, key):
        return None


def fresh_graph(temp_dir):
    os.environ["XDG_DATA_HOME"] = temp_dir
    Graph._instances.clear()
    with patch("spacy.load", return_value=object()):
        return Graph("test", logging.getLogger("test"), FakeConfig())


class RelationVocabularyTests(unittest.TestCase):
    def test_legacy_names_normalise(self):
        self.assertEqual(normalize_relation("have_name"), RelationType.HAS_PROPERTY)
        self.assertEqual(normalize_relation("is_part_of"), RelationType.HAS_PART)
        self.assertEqual(normalize_relation("gibberish"), RelationType.RELATES_TO)

    def test_negation_round_trip(self):
        rel = Relation("a", "causes", "b", 0.5, negated=True)
        self.assertTrue(rel.get_negated())
        self.assertEqual(rel.get_type(), RelationType.CAUSES)
        self.assertIn("not", str(rel))
        restored = Relation.fromJSON(rel.toJSON())
        self.assertTrue(restored.get_negated())
        self.assertEqual(restored.get_type(), RelationType.CAUSES)


class MigrationTests(unittest.TestCase):
    def test_legacy_database_migrates(self):
        import tempfile

        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = os.path.join(temp_dir, "graph.sqlite")
            connection = sqlite3.connect(db_path)
            connection.execute("""CREATE TABLE nodes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name VARCHAR(100) NOT NULL,
                activation DOUBLE NOT NULL
            );""")
            connection.execute("""CREATE TABLE relations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subj VARCHAR(100) NOT NULL,
                name VARCHAR(100) NOT NULL,
                obj VARCHAR(100) NOT NULL,
                weight DOUBLE NOT NULL,
                last_decayed VARCHAR(20)
            );""")
            connection.execute(
                "INSERT INTO relations (subj, name, obj, weight) VALUES (?, ?, ?, ?);",
                ("a", "is_part_of", "b", 0.5),
            )
            connection.execute(
                "INSERT INTO relations (subj, name, obj, weight) VALUES (?, ?, ?, ?);",
                ("c", "not_causes", "d", 0.5),
            )
            connection.commit()
            connection.close()

            self.assertEqual(migrate(db_path, execute=False), 0)
            self.assertEqual(migrate(db_path, execute=True), 0)

            connection = sqlite3.connect(db_path)
            rows = connection.execute("SELECT type, negated FROM relations ORDER BY id;").fetchall()
            columns = {row[1] for row in connection.execute("PRAGMA table_info(nodes);")}
            connection.close()
            self.assertEqual(rows, [("has_part", 0), ("causes", 1)])
            self.assertTrue({"value_type", "value_text", "unit"}.issubset(columns))


class GraphBehaviourTests(unittest.TestCase):
    def setUp(self):
        import tempfile

        self.temp_dir = tempfile.TemporaryDirectory()
        self.graph = fresh_graph(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()
        Graph._instances.clear()

    def test_value_node_is_terminal_and_not_inherited(self):
        self.graph.add_relation("dog", "is_a", "animal")
        self.graph.add_relation("animal", "has_property", "speed")
        self.graph.feed_value("speed", "250ms")

        value_rels = self.graph.get_direct_relations(self.graph.get_node("speed"))
        self.assertTrue(any(rel.get_type() == RelationType.HAS_PROPERTY for rel in value_rels))

        inherited = self.graph.get_inherited_relations(self.graph.get_node("dog"))
        self.assertFalse(any("value:" in rel.get_obj() for rel in inherited))

        value_node = self.graph.get_node("value:duration:250:ms")
        self.assertTrue(value_node.is_value_node())
        self.assertEqual(value_node.get_value_text(), "250")
        self.assertEqual(value_node.get_unit(), "ms")

    def test_generate_context_includes_node_value_label(self):
        self.graph.add_relation("program", "has_property", "latency")
        self.graph.set_node_value("latency", "250ms")
        self.graph.get_node("program").set_activation(0.9)
        self.graph.get_node("latency").set_activation(0.9)
        self.graph.save_node("program")
        self.graph.save_node("latency")

        context = self.graph.generate_context()
        self.assertIn("latency (250ms)", context)
        self.assertNotIn("value:duration:250:ms", context)

    def test_generate_context_includes_attached_qualifier(self):
        self.graph.add_relation("jan", "is_a", "noah")
        self.graph.add_relation("jan", "is_a", "noah", value_spec="friend of")
        self.graph.get_node("jan").set_activation(0.9)
        self.graph.get_node("noah").set_activation(0.9)
        self.graph.save_node("jan")
        self.graph.save_node("noah")

        context = self.graph.generate_context()
        self.assertIn("jan --[is_a (value: friend of)]--> noah", context)
        self.assertNotIn("value:qualifier:friend of", context)

    def test_node_value_and_relation_value_stay_separate(self):
        payload = {
            "triples": [
                {
                    "subject": "jan", "object": "noah", "relation": "is_a",
                    "negated": False, "confidence": None,
                    "relation_value": "friend of", "node_value": None,
                },
                {
                    "subject": "program", "object": "latency",
                    "relation": "has_property", "negated": False,
                    "confidence": None, "relation_value": None,
                    "node_value": {"value_text": "250", "value_type": "duration", "unit": "ms"},
                },
            ]
        }
        self.assertEqual(self.graph.parse_json(json.dumps(payload)), 0)

        jan_noah = [
            rel for rel in self.graph.get_direct_relations(self.graph.get_node("jan"))
            if rel.get_subj() == "jan" and rel.get_obj() == "noah"
        ]
        self.assertEqual(len(jan_noah), 1)
        self.assertEqual(jan_noah[0].get_relation_value(), "friend of")
        self.assertIsNone(jan_noah[0].get_node_value() if hasattr(jan_noah[0], "get_node_value") else None)

        latency = self.graph.get_node("latency")
        self.assertEqual(latency.get_value_text(), "250")
        self.assertEqual(latency.get_unit(), "ms")
        self.assertEqual(str(latency), "latency (250ms)")

    def test_node_and_relation_display_forms_are_distinct(self):
        rel = Relation("jan", "is_a", "noah", value_text="friend of")
        node = Node("latency", value_type="duration", value_text="250", unit="ms")
        self.assertEqual(str(rel), "jan --[is_a (value: friend of)]--> noah")
        self.assertEqual(str(node), "latency (250ms)")

    def test_inputllm_schema_enforces_tokens_and_enum(self):
        from InputLLM import InputLLM

        with patch.object(InputLLM, "__init__", lambda self: None):
            llm = InputLLM()
            llm.relation_values = ["is_a", "has_property"]
        schema = llm.output_schema(["jan", "noah", "program", "latency"])
        triple = schema["properties"]["triples"]["items"]
        self.assertEqual(triple["properties"]["subject"]["enum"], ["jan", "noah", "program", "latency"])
        self.assertEqual(triple["properties"]["object"]["enum"], ["jan", "noah", "program", "latency"])
        self.assertEqual(triple["properties"]["relation"]["enum"], ["is_a", "has_property"])
        self.assertTrue(schema["properties"]["triples"]["items"]["additionalProperties"] is False)

    def test_has_part_does_not_inherit(self):
        self.graph.add_relation("wheel", "is_a", "vehicle_part")
        self.graph.add_relation("vehicle_part", "has_part", "engine")
        inherited = self.graph.get_inherited_relations(self.graph.get_node("wheel"))
        self.assertFalse(any(rel.get_type() == RelationType.HAS_PART for rel in inherited))

    def test_parse_json_accepts_schema_shape(self):
        payload = {
            "triples": [{
                "subject": "service", "object": "latency",
                "relation": "has_property", "negated": False,
                "confidence": None, "relation_value": None,
                "node_value": {"value_text": "250", "value_type": "duration", "unit": "ms"},
            }]
        }
        self.assertEqual(self.graph.parse_json(json.dumps(payload)), 0)
        self.assertTrue(os.path.exists(os.path.join(self.temp_dir.name, "louis", "graph.sqlite")))

    def test_intent_depth_caps_and_negation_route(self):
        self.assertEqual(self.graph.parse_intent("why not fail"), "WHY_NOT")
        self.assertEqual(self.graph._depth_cap("WHY"), 4)
        self.assertEqual(self.graph._depth_cap("HOW"), 2)
        self.assertEqual(self.graph._depth_cap("WHERE"), 3)
        self.assertFalse(self.graph._weak_edge_allowed("WHY", Relation("a", "relates_to", "b"), 0, 0))
        self.assertTrue(self.graph._weak_edge_allowed("RELATE", Relation("a", "relates_to", "b"), 0, 0))
        self.assertFalse(self.graph._weak_edge_allowed("RELATE", Relation("a", "relates_to", "b"), 0, 1))

    def test_negated_edge_inhibits_above_threshold_only(self):
        self.graph.add_relation("a", "causes", "b")
        target = self.graph.get_node("b")
        target.set_activation(0.8)
        source = self.graph.get_node("a")
        source.set_activation(0.8)
        negated = Relation("a", "causes", "b", 0.5, negated=True)

        self.graph.direct_keys = {("a", "causes", "b", False)}
        self.graph.seen_relations = set()
        self.graph.strengthen_relation(source, negated, 0, 0, [], {"a", "b"})
        self.assertLess(target.get_activation(), 0.8)

        target.set_activation(0.2)
        self.graph.seen_relations = set()
        self.graph.strengthen_relation(source, negated, 0, 0, [], {"a", "b"})
        self.assertEqual(target.get_activation(), 0.2)


if __name__ == "__main__":
    unittest.main()
