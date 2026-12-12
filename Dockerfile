FROM alpine:latest

COPY louis /usr/local/bin/louis
COPY src /opt/louis/
COPY requirements.txt /opt/louis/
WORKDIR /opt/louis

RUN apk add python3-dev py3-pip
RUN python3 -m venv .venv
RUN source /opt/louis/.venv/bin/activate && pip install -U pip setuptools && pip install -r /opt/louis/requirements.txt

RUN mkdir -p $XDG_STATE_HOME/louis
RUN mkdir -p $XDG_DATA_HOME/louis
RUN mkdir -p $XDG_CONFIG_HOME/louis

VOLUME ["/root/.config/louis"]
VOLUME ["/root/.local/share/louis"]
VOLUME ["/root/.local/state/louis"]
EXPOSE 8000/tcp

ENTRYPOINT ["louis", "api"]
