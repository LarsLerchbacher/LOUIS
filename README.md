L.O.U.I.S
=========

```text
██╗         ██████╗    ██╗   ██╗   ██╗   ███████╗   
██║        ██╔═══██╗   ██║   ██║   ██║   ██╔════╝   
██║        ██║   ██║   ██║   ██║   ██║   ███████╗   
██║        ██║   ██║   ██║   ██║   ██║   ╚════██║   
███████╗██╗╚██████╔╝██╗╚██████╔╝██╗██║██╗███████║██╗
╚══════╝╚═╝ ╚═════╝ ╚═╝ ╚═════╝ ╚═╝╚═╝╚═╝╚══════╝╚═╝
    Lars Optimized Useful Intelligent System
```
> [!NOTE]
> I am very sorry for the problems in recent updates. I think that I have fixed most remaining issues now. Thank you for your patience!

> [!WARNING]  
> LOUIS is an experimental personal project and is currently under active development. Some features may be unstable.

> [!CAUTION]
> THIS PROJECT TRADES CONTROL OVER THE AIs ACTIONS FOR AN INDEPENDENT AGENT! In light of recent evens, it may be wise to only run this agent in a sandboxed environment such as a container with limited file access and never let it touch critical files and infrastructure by using external safeguards.

LOUIS is also available on [DockerHub](https://hub.docker.com/r/larslerchbacher/louis).

## What is LOUIS
LOUIS is an experimental AI agent and API built around a custom long-term memory system based on a semantic network and spreading activation. It is primarily designed to be used as an OpenAI compatible endpoint provider (like a custom model), with an additional CLI for direct interaction.

## Memory

Instead of representing long-term memory as a collection of text snippets, LOUIS stores information as a semantic network consisting of concepts and weighted relations. Queries activate relevant nodes, and activation propagates through the network to retrieve related information. This also allows it to do some basic reasoning at memory level (e.g. `Socrates is_a human`, `human has_property mortal` can lead to `Socrates has_property mortal`).

## How can I use LOUIS?

The best way to use LOUIS is via docker. Pull the image from dockerhub using `docker image pull larslerchbacher/louis` and run it with `docker run -v ./config:/root/.config/louis -v ./share:/root/.local/share/luis -v ./state:/root/.local/state/louis -p whateverPortYouLike:8000 --name louis -d larslerchbacher/louis:latest` with the configuration lying in ./config and the direcotries for state and share data being created. The container will write to them, so you can access the logs from outside the container.

### Manual Installation

You can download it, create a python virtual environment and install the requirements from `requirements.txt`.
Edit the default config.json file, add your own API key (the included one is invalid, if you're wondering, uploaded it by mistake), set your name, the name of the AI and adjust its personality prompt.

### Quick start with terminal chat
The terminal chat has been removed, as it got partially broken by previous updates. It serves no further purpose, as all functionality is available via the API.


### Intended use
The intended use of LOUIS is via its API. You can use it with tools like OpenWebUI, HomeAssistant or anything that calls an OpenAI compatible endpoint. For this to work, you need to add an OpenAI endpoint to your program of choice, pointing to the IP address of the LOUIS server at port 8000.


### Memory
The LOUIS CLI also has support for manual memory interactions, to view or edit the agents memory. This is available with the graph command and the following subcommands:

`python main.py graph show` opens the graph view in the browser (is updated every write, just reload the page)<br>
`python main.py graph query` Queries the memory for a term. You will get exactly what LOUIS sees too, when querying his memory.<br>
`python main.py graph write` Writes a fact to memory. State the fact in VERY simple language. The extractor LLM easily misinterprets stuff (especially if the sentece is more complex than the following form), so try to stick to one fact per sentence. Facts should be rephrasable to the form: `subj --- relation --> object`. This is what the graph stores internally.


### Cron Management (Automations)
The `cron` command is a wrapper around OpenWebUI's automations API. It lets you create and manage scheduled prompts that run LOUIS automatically on a recurring schedule. To use it, make sure your config file contains valid values for the keys `openwebui_url`, `openwebui_token`, and (optionally) `openwebui_ca_cert`. The command is split into five subcommands:

`python main.py cron list`: lists all existing automations from the OpenWebUI instance. Returns a JSON array with each automation's ID, name, prompt, etc.<br>
`python main.py cron add NAME PROMPT RRULE`: adds a new automation. Provide a human-readable `NAME`, an actual `PROMPT` that will be executed by the agent (e.g., "Check for system updates"), and a standard RFC 5545-compatible recurrence rule (`RRULE`) to define when it runs. The model used is set from the LOUIS configuration.<br>
`python main.py cron update ID NAME PROMPT RRULE IS_ACTIVE`: modifies an existing automation. All parameters work just like in `cron add`, except that you specify which automation to modify by giving its unique ID and adding a Boolean flag indicating if it should be active or not. The string value can be either "true" or "false", depending on whether the prompt will run automatically.<br>
`python main.py cron delete ID`: removes an automation from OpenWebUI. Replace `ID` with the appropriate ID returned by the list command.<br>
`python main.py cron run ID`: triggers a specific automation immediately without waiting for its scheduled time. This is useful for debugging prompts before enabling them on their normal schedule.<br>


## What makes LOUIS special

Aside from the fact, that it uses a semantic network as its main memory system, LOUIS also features a custom interaction loop:

1. The user sends input
2. The agent decides which tool to use. If none is selected go to step 6
3. The tool gets executed.
4. The results get added to the messages
5. Go to step 2
6. The user is prompted for their next message

The interaction loop itself is relatively straightforward. What is more unusual is the set of tools available to the agent:

- msg: The message tool allows the agent to communicate with the user. As it is a tool itself, it can be used between other tool calls, enabling the agent to give regular status updates. It can also be used to ask the user a question and pause the execution until an answer is received. This allows it to ask for clarification instead of guessing.
- mem_get: Queries the memory graph
- mem_write: Writes facts to the memory
- mem_delete: Delete wrong/old nodes and relations for memory
- exec: Execute a shell command. Commands that take longer than 30 seconds are executed in the background. Only one command can be run at a time, but the agent can choose to overwrite the current task with a new one, in case it runs a non-terminating command.
- checkProc: Get the output of the last exec command
- listTools: get all tools defined in capabilities
- loadTool: load a capability tool into the toolset
- unloadTool: remove a capability tool from the toolset


## Capabilities

LOUIS uses a different approach than OpenClaw, when it comes to adding features.

We have 'capabilities', which consist of two files each, a json file defining tools and a python file containing the tool's functionality and a function map. The agent can list, load and unload tools as required, so no unneeded tools stay in the toolset and increase the cost per turn.

The json files contain an array called "tools" where you can put your new tools in the OpenAI format:
```json
{
	"tools": [
		{
			"type": "function",
			"function": {
				"name": "getTime",
				"description": "Get the current system time",
				"parameters": {}
			}
		}
	]
}
```

The python file contains the matching functions and at the bottom the FUNCS map, which tells LOUIS which function to execute when the corresponding tool gets called.
```python
import time

def getTime() -> str:
    return time.localtime(time.time())

FUNCS = {
        "getTime": getTime
}
```

This is the major difference to OpenClaw, which exposes all available skills and tools every turn, regardless of the task. Our approach reduces token usage **immensely**.


## History

If you're interested, check HISTORY.md

