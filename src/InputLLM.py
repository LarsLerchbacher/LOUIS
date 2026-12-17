"""
	This file is part of LOUIS
	LOUIS is free software: you can redistribute it and/or modify it under the terms of the GNU Affero General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version.
	LOUIS is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General Public License for more details
	
	You should have received a copy of the GNU Affero General Public License along with LOUIS. If not, see <https://www.gnu.org/licenses/>.
"""

from openai import OpenAI


class InputLLM():
    """Parses natural language into schema-enforced graph triples.

    The structured output schema is built from Graph.RelationType so the API
    request and the graph share one closed relation vocabulary. Relation
    qualifiers and node values are separate fields.
    """

    def __init__(self, model: str, api_key: str, base_url: str, config=None):
        """Initialise InputLLM with model, endpoint, and optional config."""
        from Graph import RelationType

        self.config = config
        self.model = model
        self.relation_values = [member.value for member in RelationType]
        self.prompt = """
You are a graph extraction system.

Convert the sentence into a complete set of directed triples.

INPUT:

* Original source text
* A set of lemmatized tokens from the sentence

RULES:

1. subject and object MUST each be exactly one token from the provided token set. Do not combine, split, rename, or reinterpret tokens.
2. relation MUST be exactly one of the closed enum values supplied by the output schema.
3. negated MUST be true when the sentence states the negative, for example "X does not cause Y" or "A is not installed on B".
4. confidence is optional; use null when the model does not provide one.
5. relation_value is ONLY for descriptive qualifiers that modify the relation, such as "friend of" in "Jan is a friend of Noah". A relation_value is never a subject, object, node_value, or separate triple. If a phrase such as "friend of" is not an exact token, put it in relation_value verbatim and keep the exact tokens for subject and object.
6. node_value is for scalar data on the object node, such as "250ms" in "program has latency of 250ms". The object stays "latency"; the value goes in node_value.
7. Do NOT put node_value on the relation. Do NOT put relation_value on a node.
8. subject and object MUST be exact tokens from the provided token set, preserving compound tokens such as "hoi4" and "friend of". Do not split or duplicate a token into several triples.
9. Identify ALL explicit relationships. Do not stop after the first relation.
10. Do NOT infer facts not present in the sentence.
11. Do NOT use conjunctions as relation names.
12. Resolve pronouns only from tokens in the same sentence. Skip the triple if no valid resolution exists.
13. Fold prepositions into relation_value or the relation choice semantically. Never emit a bare preposition as a relation.
14. relation_value and node_value are mutually exclusive fields with different meanings. A descriptive phrase belongs in relation_value; a measurement or scalar quantity belongs in node_value. Never emit both for the same fact unless the sentence contains two distinct facts.
>>>>>>> memory-upgrade

EXAMPLES:

"Jan is a friend of Noah" -> subject "jan", relation "is_a", object "noah", relation_value "friend of", node_value null.
"program has latency of 250ms" -> subject "program", relation "has_property", object "latency", relation_value null, node_value "250ms".

OUTPUT FORMAT:

Return an object with a single "triples" array. Every triple must contain subject, object, relation, negated, confidence, relation_value, and node_value.

Do not wrap the answer in markdown.
"""
        self.messages = [{"role": "system", "content": self.prompt}]
        self.client = OpenAI(api_key=api_key, base_url=base_url)

    def output_schema(self, allowed_tokens: list[str] | None = None) -> dict:
        """Return the strict JSON schema sent to the API."""
        value_object = {
            "type": "object",
            "properties": {
                "value_text": {"type": "string"},
                "value_type": {"type": "string"},
                "unit": {"type": ["string", "null"]},
            },
            "required": ["value_text", "value_type", "unit"],
            "additionalProperties": False,
        }
        triple_schema = {
            "type": "object",
            "properties": {
                "subject": {"type": "string", "enum": allowed_tokens} if allowed_tokens else {"type": "string"},
                "object": {"type": "string", "enum": allowed_tokens} if allowed_tokens else {"type": "string"},
                "relation": {
                    "type": "string",
                    "enum": self.relation_values,
                },
                "negated": {"type": "boolean"},
                "confidence": {"type": ["number", "null"]},
                "relation_value": {"type": ["string", "null"]},
                "node_value": {
                    "anyOf": [
                        {"type": "string"},
                        value_object,
                        {"type": "null"},
                    ]
                },
            },
            "required": [
                "subject", "object", "relation", "negated", "confidence",
                "relation_value", "node_value"
            ],
            "additionalProperties": False,
        }
        return {
            "type": "object",
            "properties": {
                "triples": {"type": "array", "items": triple_schema},
            },
            "required": ["triples"],
            "additionalProperties": False,
        }

    def send(self, message: str, allowed_tokens: list[str] | None = None) -> str:
        """Send a message to the LLM and return schema-constrained JSON."""
        self.messages.append({"role": "user", "content": message})

        response = self.client.chat.completions.create(
            model=self.model,
            messages=self.messages,
            temperature=0.0,
            reasoning_effort=(
                self.config.get_value("reasoning_effort_graph")
                if self.config is not None else None
            ) or "low",
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "graph_triples",
                    "strict": True,
                    "schema": self.output_schema(allowed_tokens),
                },
            },
        )

        assistant_message = response.choices[0].message
        content = assistant_message.content
        if content is None:
            raise RuntimeError("InputLLM returned an empty structured response.")

        self.messages.append({"role": "assistant", "content": content})
        return content
