FROM debian:latest

COPY src /opt/louis/
COPY requirements.txt /opt/louis/
WORKDIR /opt/louis
RUN apt update
RUN apt full-upgrade -y

RUN apt install python3.13 python3.13-venv -y
RUN python3.13 -m venv .venv
COPY louis /usr/local/bin/louis
RUN /bin/bash -c "source /opt/louis/.venv/bin/activate && pip install -U pip setuptools && pip install -r /opt/louis/requirements.txt"

RUN mkdir -p $XDG_STATE_HOME/louis
RUN mkdir -p $XDG_DATA_HOME/louis
RUN mkdir -p $XDG_CONFIG_HOME/louis

VOLUME ["/root/.config/louis"]
VOLUME ["/root/.local/share/louis"]
VOLUME ["/root/.local/state/louis"]
EXPOSE 8000/tcp

ENTRYPOINT ["/usr/local/bin/louis", "api"]
