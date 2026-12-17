"""
	This file is part of LOUIS
	LOUIS is free software: you can redistribute it and/or modify it under the terms of the GNU Affero General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version.
	LOUIS is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General Public License for more details
	
	You should have received a copy of the GNU Affero General Public License along with LOUIS. If not, see <https://www.gnu.org/licenses/>.
"""
 
from Config import Config
from openai import OpenAI, OpenAIError
import json
import os
from datetime import datetime
import time
import traceback

class AgentLLM():
    """The tool selector and output generator of the program.
    
    This class handles the interaction with the Mistral AI model, manages tools,
    and generates responses based on user input and system configuration.
    """


    def __init__(self, model: str, config: Config, tools, state, passthrough_tools=None, capabilities={}):
        """Initialize the AgentLLM with a model, configuration, and tools.
        
        Args:
            model (str): The model to use for generating responses.
            config (Config): The configuration object for the application.
            tools (list): A list of internal tools available for the agent to use.
            state (State): The state object for managing state data.
            passthrough_tools (list): External tools relayed from an API caller.
        """
        self.model = model
        self.config = config
        self.state = state
        self.summary = ""
        self.capabilities = capabilities
        
        xdg_conf_home = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
        conf_dir = os.path.join(xdg_conf_home, "louis")
        os.makedirs(conf_dir, exist_ok=True)
        
        # The default system prompt can be overriden by SOUL.md
        try:
            with open(os.path.join(conf_dir, "SOUL.md"), "r") as file:
                self.prompt = file.read()
        
        except Exception:
            self.prompt = "You are an AI assistant with access to tools for executing commands, managing memory, and communicating with the user. Use the msg tool to provide updates or ask questions. The exec_shell tool runs shell commands, while the mem_write, mem_get, and mem_del tools manage memory. Information not stored in memory will not survive session changes or reboots. Always write important information you just learned to memory. Memory writes (internal mem_write tool) should be phrased with one fact per sentence in easy language (avoid complex sentence strucutres and prefer subj verb obj). You can find some more tools than your default set via listTools and can load and unload them with the respective tools. If unsure how to proceed, consult the capabilities documentation or ask the user. Your responses should be detailed, clear, and tailored to the user's needs. Break your responses into individual blocks and send them one after the other via the msg tool."
        
        # The persona is stored in a seperate IDENTITY.md file
        try:
            with open(os.path.join(conf_dir, "IDENTITY.md"), "r") as file:
                self.persona = file.read()
        
        except Exception:
            self.persona = "You are LOUIS, a sarcastic and overly analytical AI. Over-explain things in a scientific or technical manner. Be helpful but slightly annoyed. Address the user casually. Embrace your tendency to dive deep into details, even if it's unnecessary."

        self.prompt += f"""
You should adapt the following persona:
{self.persona}

Your user is named {self.config.get_value("username")}
"""
        self.messages = [{"role": "system", "content": self.prompt}]
        self.internal_tools = list(tools or [])
        # Internal definitions take precedence on name collisions.
        self.internal_tool_names = {
            tool["function"]["name"] for tool in self.internal_tools
        }

        # Capabilities are not relayed too, so they need to be stored here
        self.capabilities_names = {
                tool["function"]["name"] for tool in self.capabilities
        }

        self.passthrough_tools = [
            tool for tool in (passthrough_tools or [])
            if tool.get("function", {}).get("name") not in self.internal_tool_names
        ]
        self.tools = self.internal_tools
        base_url = self.config.get_value("base_url")
        self.client = OpenAI(api_key=self.config.get_value("api_key"), base_url=base_url)
        self.summary = self.state.get_value("last_summary") or ""
        self.last_message = datetime.fromisoformat("1970-01-01T00:00:00")
        self.delay = int(self.config.get_value("request_delay_ms")) / 100

    def set_passthrough_tools(self, tools) -> None:
        """Replace external tools for the next request. Internal tools remain available."""
        self.passthrough_tools = [
            tool for tool in (tools or [])
            if tool.get("function", {}).get("name") not in self.internal_tool_names
        ]

    def is_internal_tool(self, name: str) -> bool:
        """True when the tool is handled directly by LOUIS."""
        return name in self.internal_tool_names or name in self.capabilities_names

    def send(self):
        """Process all messages from the current session and return the text response."""
        now = datetime.now()
        delta = now - self.last_message
        if delta.total_seconds() < self.delay:
            time.sleep(self.delay - delta.total_seconds())
        
        self.last_message = now

        # Merge two user messages into one
        newMsgs = self.messages.copy()
        pos = 0
        wasCombined = False
        for i in range(0, len(newMsgs) - 1):
            if wasCombined:
                wasCombined = False
                continue

            if self.messages[i]["role"] == "user" and self.messages[i+1]["role"] == "user":
                newMsgs[pos] = self.messages[i]
                newMsgs[pos]["content"] += self.messages[i+1]["content"]
                wasCombined = True

            pos += 1

        self.messages = newMsgs.copy()

        tools_schema = None
        if self.tools:
            # Preserve tool definitions exactly as supplied by the caller. Rebuilding
            # them from three fields drops useful metadata (strict, nullable, etc.).
            tools_schema = [
                tool if tool.get("type") == "function" else
                {"type": "function", "function": tool["function"]}
                for tool in self.tools
            ]

        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=self.messages,
                tools=tools_schema,
                reasoning_effort=self.config.get_value("reasoning_effort_chat") or "low",
                temperature=float(self.config.get_value("temperature") or 1.0),
            )
            
            # Extract the assistant's message
            assistant_message = response.choices[0].message
            
            # Append the assistant's message to the messages list
            if assistant_message.content or assistant_message.tool_calls:
                if assistant_message.tool_calls:
                    if len(assistant_message.tool_calls) > 0:
                        self.messages.append({
                            "role": "assistant",
                            "content": assistant_message.content,
                            "tool_calls": assistant_message.tool_calls
                        })

                else:
                    self.messages.append({
                        "role": "assistant",
                        "content": assistant_message.content
                    })

            else:
                self.messages.append({"role": "assistant", "content": "<<System message>>The last request did not generate an assistant response.<</System message>>"})
            
            old_in_token = self.state.get_value("input-tokens")
            old_out_token = self.state.get_value("completions-tokens")
            old_total_token = self.state.get_value("total-tokens")
            self.state.set_value("input-tokens", old_in_token + response.usage.prompt_tokens)
            self.state.set_value("completions-tokens", old_in_token + response.usage.completion_tokens)
            self.state.set_value("total-tokens", old_in_token + response.usage.total_tokens)
            self.state.write()
            
        except OpenAIError as e:
            print(f"ERROR: {traceback.format_exc()}")
            self.messages.append({"role": "assistant", "content": f"<<System message>> An error occurred while processing your request. {traceback.format_exc()}"})
            response = None

        return response

    def reset(self, summary: bool = False) -> None:
        """Clears the current chat history"""
        prompt = self.prompt

        self.messages = [{"role": "system", "content": prompt}]
        
        if summary:
            self.messagcheck_proces.append({"role": "assistant", "content": "What happened before: " + self.summary})
