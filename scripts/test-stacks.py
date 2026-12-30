#!/usr/bin/env python3
"""Starts the ingress and observability stacks from their real compose files and config, and checks that they work.

Runs in CI. Run it locally with Python 3.11 or newer and Docker Compose, but not on the server (see docs/SETUP.md).

- Everything it creates has a random name starting with homelab-test-, and is removed at the end.
- cloudflared isn't started, and every variable from Komodo gets a dummy value.
- Every network is internal, except one that only Traefik joins, so nothing else can reach the internet. An alert
  can't be delivered, whatever the rules do. Every request below goes through Traefik.
- Docker picks the networks' subnets, so they can't clash with a real one. In the copy of Traefik's config, they replace
  the real ingress network's subnet.
"""
import base64
import http.client
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

DOMAIN = "homelab.test"
SOCKET = "/var/run/docker.sock"
TRAEFIK = Path("stacks/ingress/traefik")
ROUTES = TRAEFIK / "dynamic"
# The ingress network's subnet, as Traefik's config has it. scripts/check-config.py checks that it is the right one.
SUBNET = "172.31.255.0/24"
PROVISIONING = Path("stacks/observability/grafana/provisioning")
# The top-level keys that Grafana 13.4 reads in each folder's YAML files, from pkg/services/provisioning/*/types.go in
# its source. It ignores any other key without an error.
SECTIONS = {
    "datasources": {"datasources", "deleteDatasources"},
    "dashboards": {"providers"},
    "alerting": {
        "groups", "contactPoints", "policies", "muteTimes", "templates",
        "deleteRules", "deleteContactPoints", "resetPolicies", "deleteMuteTimes", "deleteTemplates",
    },
}
# Where Grafana's API lists what it loaded from the alerting files, by section: the path, and what identifies an item.
ALERTING_API = {
    "groups": ("alert-rules", "uid"),
    "contactPoints": ("contact-points", "uid"),
    "muteTimes": ("mute-timings", "name"),
    "templates": ("templates", "name"),
}
# What the docker command needs from the caller's environment. Nothing else is passed on, so no real value can end up
# in a container or a log.
DOCKER_ENV = ["PATH", "HOME", "DOCKER_CONFIG", "DOCKER_CONTEXT", "DOCKER_HOST", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"]
PREFIX = f"homelab-test-{secrets.token_hex(3)}"
# The set of labels of everything this test's own containers logged, asked for through Grafana.
LOKI_SERIES = f"/api/datasources/uid/loki/resources/series?match%5B%5D=%7Bapp%3D~%22{PREFIX}.%2B%22%7D"


class Failed(Exception):
    """A check that failed. Its message is shown without a traceback."""


def run(*command, **options):
    """Runs a command and returns its output. If it fails, its output and errors are in the message."""
    result = subprocess.run(command, capture_output=True, text=True, **options)
    if result.returncode:
        raise Failed(f"{' '.join(command)} failed:\n{result.stdout.strip()}\n{result.stderr.strip()}")
    return result.stdout


def expect(condition, message):
    if not condition:
        raise Failed(message)


def repo_files(folder):
    """The files in a folder, without ignored ones such as .DS_Store."""
    output = run("git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", str(folder))
    return sorted(Path(name) for name in output.split("\0") if name and Path(name).is_file())


def without_comments(path):
    return re.sub(r"(?m)(^|\s)#.*$", "", path.read_text())


def items(text, key, place):
    """The items of a list in a YAML file, each as text with its own keys at the start of a line.

    There is no YAML reader in the standard library. This only reads the style that the files use, and fails on others.
    """
    match = re.search(rf"(?m)^{key}:[ ]*\n((?:[ -].*\n|\n)*)", text + "\n")
    first = match and re.match(r"\n*( *)- ", match[1])
    expect(first, f"{place}: write {key} as a list with one item or more, each starting with a dash on its own line")
    parts = re.split(rf"(?m)^{first[1]}- ", match[1])[1:]
    return [textwrap.dedent(f"{first[1]}  {part}") for part in parts]


def value(item, key, place):
    match = re.search(rf"(?m)^{key}:[ ]+[\"']?([^\s\"'].*?)[\"']?[ ]*$", item)
    expect(match, f"{place}: write {key}: on its own line in every item, without quotes around {key}. One has:\n{item.strip()[:300]}")
    return match[1]


def read_provisioning():
    """What Grafana should load: the name or uid of everything in its provisioning files, by section."""
    expected = {name: [] for name in ["datasources", "dashboards", "policies", *ALERTING_API]}
    for path in repo_files(PROVISIONING):
        folder = path.relative_to(PROVISIONING).parts[0]
        if folder == "dashboards" and path.suffix == ".json":
            try:
                expected["dashboards"].append(json.loads(path.read_text())["uid"])
            except (ValueError, LookupError, TypeError):
                raise Failed(f"{path}: it has to be valid JSON with a uid. Run scripts/check-config.py") from None
            continue
        read = path.parent == PROVISIONING / folder and folder in SECTIONS and path.suffix in (".yaml", ".yml")
        expect(read, f"{path}: Grafana, or this test, doesn't read files here. Move or rename it, or change the test")
        text = without_comments(path)
        expect(re.search(r"(?m)^apiVersion: 1[ ]*$", text), f"{path}: add apiVersion: 1")
        # Every line that isn't indented or a list item.
        keys = [line.partition(":")[0] for line in re.findall(r"(?m)^[^\s-].*|^---.*", text)]
        unknown = set(keys) - {"apiVersion"} - SECTIONS[folder]
        expect(not unknown, f"{path}: Grafana ignores {', '.join(sorted(unknown))}. In {folder}, it reads {', '.join(sorted(SECTIONS[folder]))}")
        expect(len(keys) > 1, f"{path}: it has nothing for Grafana to load")
        for key in set(keys) - {"apiVersion"}:
            found = items(text, key, path)
            if key == "groups":
                found = [rule for group in found for rule in items(group, "rules", path)]
            elif key == "contactPoints":
                found = [receiver for point in found for receiver in items(point, "receivers", path)]
            if key == "datasources":
                expected[key] += [value(item, "uid", path) for item in found]
            elif key == "policies":
                expected[key] += [value(item, "receiver", path) for item in found]
            elif key in ALERTING_API:
                expected[key] += [value(item, ALERTING_API[key][1], path) for item in found]
    for key in ("datasources", "dashboards", "groups", "contactPoints", "policies"):
        expect(expected[key], f"{PROVISIONING}: found no {key}, so there would be nothing to test")
    return expected


def read_routes():
    """The hostnames in the route files, without the domain, and how many rules there are."""
    hosts, rules = set(), 0
    for path in repo_files(ROUTES):
        text = without_comments(path)
        found = re.findall(r'`([\w-]+)\.\{\{\s*env "DOMAIN"\s*\}\}`', text)
        count = len(re.findall(r"\brule[\"']?\s*[:=]", text))
        expect(found or not count, f'{path}: write the hostname in its rule as Host(`name.{{{{ env "DOMAIN" }}}}`)')
        hosts |= set(found)
        rules += count
    expect(hosts, f"{ROUTES}: found no hostnames, so there would be nothing to test")
    return hosts, rules


class Stack:
    """A copy of a stack's compose file, changed only so that it can run beside anything else."""

    def __init__(self, name, folder):
        self.name = name
        self.project = f"{PREFIX}-{name}"
        self.environment = {name: os.environ[name] for name in DOCKER_ENV if name in os.environ}
        self.config = self.read()
        self.external = self.isolate()
        self.file = Path(folder, f"{name}.json")

    def read(self):
        """The compose file as Docker Compose reads it, with the values that its Stack in Komodo sets."""
        stacks = tomllib.loads(Path("komodo/stacks-core.toml").read_text())["stack"]
        environment = next(stack for stack in stacks if stack["name"] == self.name)["config"].get("environment", "")
        values = dict(re.findall(r"(?m)^[ \t]*(\w+)[ \t]*=[ \t]*(.*?)[ \t]*$", environment))
        # Random, because one is Grafana's password, and anything on this machine can reach it through Traefik's port.
        dummies = {name: re.sub(r"\[\[.*?\]\]", lambda _: secrets.token_hex(16), value) for name, value in values.items()}
        self.environment |= dummies | {"DOMAIN": DOMAIN}
        file = Path(f"stacks/{self.name}/compose.yaml")
        expect("env_file" not in without_comments(file), f"{file}: this test can't use env_file, which could hold real values")
        command = ["docker", "compose", "-p", self.project, "-f", str(file), "--env-file", "/dev/null"]
        return json.loads(run(*command, "config", "--format", "json", env=self.environment))

    def isolate(self):
        """Renames or removes what the copy would share with the real stack. Returns the external networks."""
        external = []
        for network in self.config["networks"].values():
            if network.get("external"):
                network["name"] = f"{PREFIX}_{network['name']}"
                external.append(network["name"])
            else:
                # Without a name, it gets one from the project.
                network.clear()
                network["internal"] = True
        self.config["volumes"] = {name: {} for name in self.config.get("volumes", {})}
        for name, service in self.config["services"].items():
            for mount in service.get("volumes", []):
                source = mount.get("source", "")
                here = mount["type"] != "bind" or source == SOCKET or Path(source).is_relative_to(Path.cwd())
                expect(here, f"{self.name}: {name} mounts {source}, which could hold real data. Change the test to replace it")
            expect("networks" in service, f"{self.name}: {name} has a network_mode, so it could reach the internet. Change the test")
            # Traefik's routes use the real container names.
            for network, options in service["networks"].items():
                options = options or {}
                aliases = [*options.get("aliases", []), f"{self.name}-{name}-1"]
                service["networks"][network] = options | {"aliases": aliases}
            # A container that stops is reported straight away, instead of starting again and again.
            service["restart"] = "no"
        return external

    def command(self, *arguments):
        self.file.write_text(json.dumps(self.config))
        return ["docker", "compose", "-p", self.project, "-f", str(self.file), *arguments]

    def compose(self, *arguments):
        return run(*self.command(*arguments), env=self.environment)

    def pull(self):
        # Registries fail now and then, and a failure here would stop a deploy.
        for attempt in range(3):
            if attempt:
                time.sleep(10)
            try:
                return self.compose("pull", "--quiet", "--policy", "missing")
            except Failed as error:
                last = error
        raise last

    def expect_running(self):
        label = f"label=com.docker.compose.project={self.project}"
        states = run("docker", "ps", "--all", "--filter", label, "--format", "{{.Names}}: {{.Status}}")
        stopped = [state for state in states.splitlines() if re.search(r": (Exited \([^0]|Dead)", state)]
        expect(not stopped, f"A container stopped. {', '.join(stopped)}")


class Client:
    """Sends requests to Traefik with an app's hostname, as cloudflared does."""

    def __init__(self, address, password):
        self.address = address
        self.login = "Basic " + base64.b64encode(f"admin:{password}".encode()).decode()
        # Ignores any proxy that is set in the caller's environment.
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, app, path, body=None):
        headers = {"Host": f"{app}.{DOMAIN}", "Content-Type": "application/json"}
        if app == "grafana":
            headers["Authorization"] = self.login
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(f"http://{self.address}{path}", data, headers)
        try:
            with self.opener.open(request, timeout=10) as response:
                return response.read().decode()
        except urllib.error.HTTPError as error:
            raise Failed(f"{app}: HTTP {error.code} for {path}: {error.read().decode(errors='replace')[:500]}") from None
        except (OSError, http.client.HTTPException) as error:
            raise Failed(f"{app}: no answer for {path}: {error}") from None

    def json(self, app, path, body=None):
        reply = self.request(app, path, body)
        try:
            return json.loads(reply)
        except ValueError:
            raise Failed(f"{app}: the reply for {path} isn't JSON: {reply[:500]}") from None


def wait_for(description, check, stacks, seconds):
    """Repeats a check until it passes, a container stops or the time is up."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            result = check()
            break
        except Failed as error:
            last = error
        except (LookupError, TypeError) as error:
            last = f"The reply isn't in the expected form: {error!r}"
        for stack in stacks:
            stack.expect_running()
        if time.monotonic() > deadline:
            raise Failed(f"{description}: not after {seconds} seconds. {last}")
        time.sleep(1)
    print(f"ok: {description}", flush=True)
    return result


def check_routes(client, hosts, rules):
    """Every hostname in the route files is loaded, and Traefik found nothing wrong with any route or service."""
    routers = client.json("traefik", "/api/http/routers?per_page=1000")
    services = client.json("traefik", "/api/http/services?per_page=1000")
    bad = [f"{item['name']}: {item.get('error')}" for item in routers + services if item["status"] != "enabled"]
    expect(not bad, f"Traefik reports errors: {'; '.join(bad)}")
    for protocol, kinds in client.json("traefik", "/api/overview").items():
        if protocol in ("http", "tcp", "udp"):
            for kind, count in kinds.items():
                expect(not count["errors"] and not count["warnings"], f"Traefik reports errors in {protocol} {kind}: {count}")
    loaded = [router["rule"] for router in routers if router["provider"] == "file"]
    missing = {host for host in hosts if f"`{host}.{DOMAIN}`" not in " ".join(loaded)}
    expect(not missing, f"Traefik hasn't loaded the routes for {missing}")
    expect(len(loaded) == rules, f"The files in {ROUTES} have {rules} rules, but Traefik loaded {len(loaded)}: {loaded}")


def copy_traefik_config(traefik, folder, subnets):
    """Gives Traefik a copy of its config that accepts requests from this test's networks, instead of the real one."""
    source = str(Path.cwd() / TRAEFIK)
    mounts = [mount for mount in traefik["volumes"] if mount.get("source") == source]
    expect(len(mounts) == 1, f"traefik doesn't mount {TRAEFIK} once. Change the test")
    copy = Path(folder, "traefik")
    changed = set()
    for path in repo_files(TRAEFIK):
        text, count = re.subn(
            rf"(?m)^([ ]*- ){re.escape(SUBNET)}[ ]*$", lambda match: "\n".join(match[1] + subnet for subnet in subnets), path.read_text()
        )
        if count:
            changed.add(path)
        target = copy / path.relative_to(TRAEFIK)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    wanted = {TRAEFIK / "traefik.yml", ROUTES / "ingress-only.yml"}
    expect(changed == wanted, f"{SUBNET} should be on a line of its own in {', '.join(map(str, sorted(wanted)))}, and nowhere else")
    mounts[0]["source"] = str(copy)


def probe(stack, service, host, forwarded):
    """The status and body that a container on one of Traefik's networks gets for a hostname."""
    headers = ["--header", f"Host: {host}.{DOMAIN}", "--header", f"X-Forwarded-For: {forwarded}"]
    command = stack.command("exec", "-T", service, "wget", "-S", "-T", "5", "-O", "-", *headers, "http://ingress-traefik-1/")
    result = subprocess.run(command, capture_output=True, text=True, env=stack.environment)
    status = re.search(r"HTTP/1\.1 (\d+)", result.stderr)
    expect(status, f"{service} got no answer from Traefik for {host}: {result.stderr.strip()}")
    return status[1], result.stdout


def check_ingress_only(_, stack, hosts, inside, outside, allowed):
    """Requests from the ingress network get through, whatever address they forward. Those from an app's network don't."""
    status, reply = probe(stack, inside, "whoami", "203.0.113.7")
    expect(status == "200" and "X-Forwarded-For: 203.0.113.7" in reply, f"From the ingress network, whoami gave HTTP {status}: {reply[:500]}")
    for service, network in outside.items():
        for host in sorted(hosts):
            status, _ = probe(stack, service, host, allowed)
            expect(status == "403", f"A container on {network} got HTTP {status} from {host}, not 403, so it can skip Cloudflare Access")


def check_whoami(client, token):
    reply = client.request("whoami", f"/{token}")
    expect("Hostname: " in reply and f"GET /{token} " in reply, f"The reply isn't from whoami: {reply[:500]}")


def check_provisioning(client, expected):
    """Grafana has exactly what is in its provisioning files. It ignores some mistakes in them, or only logs an error."""
    for uid in expected["dashboards"]:
        meta = client.json("grafana", f"/api/dashboards/uid/{uid}")["meta"]
        expect(meta["provisioned"], f"Grafana didn't load the dashboard {uid} from its file")
    for section, (path, key) in ALERTING_API.items():
        reply = client.json("grafana", f"/api/v1/provisioning/{path}")
        loaded = sorted(item[key] for item in reply if item.get("provenance") == "file")
        wanted = sorted(expected[section])
        expect(loaded == wanted, f"The files have these {section}: {wanted}. Grafana loaded these: {loaded}")
    policy = client.json("grafana", "/api/v1/provisioning/policies")
    correct = policy.get("provenance") == "file" and policy["receiver"] in expected["policies"]
    expect(correct, f"Grafana isn't using the notification policy in the files: {policy}")
    return client.json("grafana", "/api/v1/provisioning/alert-rules")


def check_rule(client, rule):
    """Runs a rule's queries and expressions now, as Grafana does on its schedule."""
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    body = {"condition": rule["condition"], "data": rule["data"], "now": now}
    results = client.json("grafana", "/api/v1/eval", body)["results"]
    errors = [f"{name}: {result['error']}" for name, result in results.items() if result.get("error")]
    expect(rule["condition"] in results and not errors, f"{rule['uid']} doesn't evaluate: {'; '.join(errors) or results}")


def check_logs(client, app, token):
    """Traefik's log line for the whoami request reached Loki, with Alloy's labels. Asks through Grafana."""
    selector = f'{{app="{app}", service="traefik", stream="stdout", level="info"}}'
    query = {
        "refId": "A",
        "datasource": {"uid": "loki"},
        "expr": f'{selector} |= "{token}"',
        "queryType": "range",
        "maxLines": 10,
    }
    reply = client.json("grafana", "/api/ds/query", {"from": "now-15m", "to": "now", "queries": [query]})
    # Only looks at the data, because the reply also repeats the query.
    lines = json.dumps([frame["data"] for frame in reply["results"]["A"]["frames"]])
    expect(token in lines, f"Loki has no line for {selector}. It has {client.request('grafana', LOKI_SERIES)}")


def test(ingress, observability, folder):
    stacks = [ingress, observability]
    hosts, rules = read_routes()
    expected = read_provisioning()
    print("ok: the test can read every route and provisioning file", flush=True)

    for network in sorted({name for stack in stacks for name in stack.external}):
        run("docker", "network", "create", "--internal", network)
    # Traefik also gets the only network that isn't internal, because Docker can't publish a port without one. Requests
    # to that port come from its gateway.
    published = f"{PREFIX}_published"
    run("docker", "network", "create", published)

    # Never started: it would try to connect to Cloudflare.
    services = {name: service for name, service in ingress.config["services"].items() if "cloudflared" not in service["image"]}
    ingress.config["services"] = services
    traefik = services["traefik"]
    ingress.config["networks"]["published"] = {"name": published, "external": True}
    traefik["networks"]["published"] = {}
    traefik["ports"] = [{"target": 80, "host_ip": "127.0.0.1"}]

    def subnets(network):
        return [item["Subnet"] for item in json.loads(run("docker", "network", "inspect", network))[0]["IPAM"]["Config"]]

    ingress_network = f"{PREFIX}_ingress"
    allowed = subnets(ingress_network)
    copy_traefik_config(traefik, folder, allowed + subnets(published))

    # A container on each of Traefik's other networks, to send requests from there. Traefik's image has wget.
    probes = {}
    for key in list(traefik["networks"]):
        if key != "published":
            name = f"probe-{key.replace('_', '-')}"
            services[name] = {"image": traefik["image"], "entrypoint": ["sleep", "3600"], "init": True, "networks": {key: None}}
            probes[name] = ingress.config["networks"][key]["name"]
    inside = next((name for name, network in probes.items() if network == ingress_network), None)
    outside = {name: network for name, network in probes.items() if name != inside}
    expect(inside and outside, "Traefik should be on the ingress network and at least one app's. Change the test")

    for stack in stacks:
        stack.pull()
    print("ok: images pulled", flush=True)

    loki = observability.config["services"]["loki"]["command"]
    observability.compose("run", "--rm", "--no-deps", "loki", *loki, "-verify-config")
    print("ok: Loki's config is valid", flush=True)
    observability.compose("run", "--rm", "--no-deps", "alloy", "validate", "/etc/alloy/config.alloy")
    print("ok: Alloy's config is valid", flush=True)

    # Alloy starts with the others, and picks up Traefik's log line below.
    for stack in stacks:
        stack.compose("up", "--detach")
    password = observability.config["services"]["grafana"]["environment"]["GF_SECURITY_ADMIN_PASSWORD"]
    client = Client(ingress.compose("port", "traefik", "80").strip(), password)

    def wait(description, check, *arguments, seconds=60):
        return wait_for(description, lambda: check(client, *arguments), stacks, seconds)

    wait("Traefik loaded every route", check_routes, hosts, rules)
    token = secrets.token_hex(8)
    wait("whoami answers through Traefik", check_whoami, token)
    address = allowed[0].partition("/")[0].rpartition(".")[0] + ".5"
    wait("only the ingress network can use Traefik", check_ingress_only, ingress, hosts, inside, outside, address)
    # Its first start sets up its database.
    wait("Grafana is up", Client.request, "grafana", "/api/health", seconds=120)
    for uid in expected["datasources"]:
        wait(f"Grafana's datasource {uid} works", Client.request, "grafana", f"/api/datasources/uid/{uid}/health")
    for rule in wait("Grafana loaded everything in its provisioning files", check_provisioning, expected):
        wait(f"alert rule {rule['uid']} evaluates", check_rule, rule)
    wait("a container's log line reached Loki with its labels", check_logs, ingress.project, token)
    for stack in stacks:
        stack.expect_running()


def show_logs(stacks):
    for stack in stacks:
        print(f"\n--- {stack.name} logs", flush=True)
        subprocess.run(stack.command("logs", "--no-color", "--tail", "200"), stderr=subprocess.STDOUT, env=stack.environment)


def clean_up(stacks):
    """Removes everything the test created, by its random name. Returns the errors, so that none stops the rest."""
    errors = []

    def attempt(action, *arguments):
        try:
            return action(*arguments)
        except Failed as error:
            errors.append(str(error))
            return ""

    for stack in stacks:
        attempt(stack.compose, "down", "--volumes", "--remove-orphans", "--timeout", "0")
    networks = attempt(run, "docker", "network", "ls", "--filter", f"name=^{PREFIX}", "--format", "{{.Name}}")
    for network in networks.split():
        attempt(run, "docker", "network", "rm", network)
    return errors


def stop(*_):
    """Ends the test through its clean-up, as Ctrl-C does. A second signal doesn't interrupt that."""
    for name in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(name, signal.SIG_IGN)
    sys.exit("Stopped")


def report(message):
    if os.environ.get("GITHUB_ACTIONS"):
        # GitHub ends the message at the first line break unless they are encoded.
        message = "::error::" + message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"\n{message}", flush=True)


def main():
    os.chdir(Path(__file__).resolve().parent.parent)
    # SIGHUP comes from closing the terminal.
    for name in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(name, stop)
    with tempfile.TemporaryDirectory() as folder:
        stacks = []
        passed = False
        try:
            for name in ("ingress", "observability"):
                stacks.append(Stack(name, folder))
            test(*stacks, folder)
            passed = True
        except Failed as error:
            show_logs(stacks)
            report(str(error))
        finally:
            errors = clean_up(stacks)
            for error in errors:
                report(f"Couldn't clean up. {error}")
    if errors or not passed:
        sys.exit(1)
    print("The stacks start, and everything in their config loads")


main()
