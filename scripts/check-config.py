#!/usr/bin/env python3
"""Fails if the files that have to change together, such as when adding an app, disagree, if a compose file
breaks the rules in docs/ADDING-AN-APP.md, or if a Grafana dashboard is broken.

Runs in CI. Run it locally with Python 3.11 or newer and Docker Compose. It only reads the repo.
It never prints a value from your own environment or a .env file.
"""
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from posixpath import basename, dirname, join, normpath

ROUTES = "stacks/ingress/traefik/dynamic"
TERRAFORM = "terraform/cloudflare/variables.tf"
SETUP = "docs/SETUP.md"
PROCEDURES = "komodo/procedures.toml"
PROVISIONING = "stacks/observability/grafana/provisioning"
KOMODO_ENV = ["stacks/komodo/core.env.example", "stacks/komodo/periphery.env.example"]

SOCKET = "/var/run/docker.sock"
# Mounting any of these gives a container the Docker socket. /var/run is a link to /run.
SOCKET_PATHS = {"/", "/var", "/var/run", SOCKET, "/run", "/run/docker.sock"}
# The only services that may mount the socket, and only the socket itself. The others use the proxy.
SOCKET_SERVICES = {("komodo", "periphery"), ("observability", "socket-proxy")}

# What the docker command needs from the caller's environment, to run and to find its Compose plugin.
DOCKER_ENV = ["PATH", "HOME", "DOCKER_CONFIG"]

failed = False


def fail(file, message):
    global failed
    failed = True
    print(f"::error file={file}::{message}" if os.environ.get("GITHUB_ACTIONS") else f"{file}: {message}")


def listed(names):
    return ", ".join(sorted(names))


def strings(value):
    """Every string in parsed TOML or JSON, which leaves out the comments."""
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            yield from strings(item)
    elif isinstance(value, str):
        yield value


def not_json(name):
    """Python accepts NaN and Infinity, which aren't JSON."""
    raise ValueError(f"{name} isn't a JSON number")


def env_values(text):
    """The names and values in a Komodo environment or an env file. Komodo accepts = and : as separators."""
    pairs = re.findall(r"^[ \t]*(?:-[ \t]*)?(\w+)[ \t]*[=:][ \t]*(.*?)[ \t]*(?:[ \t]#.*)?$", text, re.M)
    return {name: value.strip("\"'") for name, value in pairs}


def without_comments(path):
    """The text of a YAML file without its comments."""
    return re.sub(r"(?m)(^|\s)#.*$", "", Path(path).read_text(encoding="utf-8"))


def compose_paths(config):
    """The paths in this repo of a Stack's compose files."""
    return [normpath(join(config.get("run_directory", ""), path)) for path in config.get("file_paths") or ["compose.yaml"]]


def compose_variables(paths):
    """The variables that compose files use, and those of them with no default."""
    used, required = set(), set()
    for path in paths:
        # $$ is an escaped $, so it is matched first and skipped.
        for braced, operator, plain in re.findall(r"\$\$|\$\{(\w+)(:?[-+?])?|\$([A-Za-z_]\w*)", without_comments(path)):
            name = braced or plain
            if name:
                used.add(name)
                if operator[-1:] not in ("-", "+"):
                    required.add(name)
    return used, required


def compose_config(stack, paths, required, supplied):
    """The compose files as Docker Compose reads them, with the values in the Stack's environment.

    Values that aren't in this repo are replaced by dummies like those in validate.yml.
    """
    values = {name: value for name, value in supplied.items() if value and "[[" not in value}
    for name in (required | {name for name, value in supplied.items() if "[[" in value}) - set(values):
        values[name] = "/tmp/dummy" if re.search("(ROOT|DIR|DIRECTORY|PATH|LOCATION)$", name) else "1"
    # Nothing else from the caller's environment is used. The empty env file stops Compose reading .env.
    values |= {name: os.environ[name] for name in DOCKER_ENV if name in os.environ}
    command = ["docker", "compose", "--project-name", stack, "--profile", "*", "--env-file", "/dev/null"]
    for path in paths:
        command += ["--file", path]
    result = subprocess.run([*command, "config", "--format", "json"], capture_output=True, text=True, env=values)
    if result.returncode:
        # Compose's own message isn't shown, because it could quote a value from a service's env_file.
        fail(paths[0], "docker compose can't read it. Run docker compose config on it to see why")
        return {}
    return json.loads(result.stdout)


def networks(config, service):
    """The full names of the networks a service joins."""
    return {config["networks"][name]["name"] for name in config["services"][service].get("networks") or {}}


def pinned(image):
    """Whether an image has a digest or an exact version, such as 1.2.3, v1.2.3 or 17-0.107.0-ferretdb-2.7.0."""
    image, _, digest = image.partition("@")
    if digest:
        return bool(re.fullmatch("sha256:[0-9a-f]{64}", digest))
    name, _, tag = basename(image).partition(":")
    # Postgres's exact versions have two numbers, such as 17.2. In other images, two numbers get new patch versions.
    return bool(re.match(r"\d+\.\d+" if name == "postgres" else r"(\d+-)?v?\d+\.\d+\.\d+", tag))


def datasources(value):
    """Every datasource uid that a dashboard refers to."""
    if isinstance(value, dict):
        source = value.get("datasource")
        if source:
            # Old dashboards give only a name.
            yield source.get("uid") if isinstance(source, dict) else source
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            yield from datasources(item)


def host_path(config, mount):
    """The path on the server that a mount gives a container, or None if it is an ordinary volume."""
    source = mount.get("source")
    if mount["type"] == "volume":
        options = config.get("volumes", {}).get(source, {}).get("driver_opts") or {}
        source = options.get("device") if "bind" in options.get("o", "") else None
    elif mount["type"] != "bind":
        return None
    return source and "/" + normpath(source).lstrip("/")


os.chdir(Path(__file__).resolve().parent.parent)

# Untracked files count too, so that a local run sees what would be committed. In CI there are none.
output = subprocess.run(
    ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], capture_output=True, text=True, check=True
).stdout
files = {path for path in output.split("\0") if path and Path(path).is_file()}

resources = {}
for path in sorted(files):
    if path.startswith("komodo/") and path.endswith(".toml"):
        for kind, items in tomllib.loads(Path(path).read_text(encoding="utf-8")).items():
            for item in items:
                name = item["name"]
                if name in resources.setdefault(kind, {}):
                    fail(path, f"Rename this {kind}: {resources[kind][name]['file']} already has one called {name}")
                resources[kind][name] = item | {"file": path}
stacks = resources["stack"]
# This repo is the one the sync reads.
this_repo = resources["resource_sync"]["homelab"]["config"]["repo"]
# Stacks that don't take their compose file from repo, and jobs in another repo. They are reported here and left out
# of everything below.
unchecked = set()
for name, stack in sorted(stacks.items()):
    # Komodo uses the first of files_on_host, linked_repo, repo and file_contents that is set.
    other_sources = [key for key in ("files_on_host", "linked_repo", "file_contents") if stack["config"].get(key)]
    repo = stack["config"].get("repo")
    if other_sources or not repo:
        unchecked.add(name)
        remove = f"remove {listed(other_sources)}, and " if other_sources else ""
        fail(stack["file"], f"Stack {name}: {remove}set repo to the repo that has its compose file, so that its rules are checked")
    elif name.startswith("job-") and repo != this_repo:
        unchecked.add(name)
        fail(stack["file"], f"Stack {name}: set repo to {this_repo}. Jobs live in this repo, in jobs/, so that their rules are checked")
own = {name for name, stack in stacks.items() if stack["config"].get("repo") == this_repo} - unchecked
jobs = {name for name in stacks if name.startswith("job-")} - unchecked
first_party = set(stacks) - own - jobs - unchecked
apps = first_party | {
    name for name in own if any(path.startswith("stacks/apps/") for path in compose_paths(stacks[name]["config"]))
}

# 1. Each Stack's files, config_files and variables.
compose_files = {}
configs = {}
for name in sorted(own):
    file, config = stacks[name]["file"], stacks[name]["config"]
    directory = normpath(config.get("run_directory", ""))
    if not any(path.startswith(f"{directory}/") for path in files):
        fail(file, f"Stack {name}: its run_directory, {directory}, has no files in this repo")
        continue
    paths = compose_paths(config)
    compose_files[name] = paths
    missing = [path for path in paths if path not in files]
    if missing:
        fail(file, f"Stack {name}: {listed(missing)} is in file_paths, but doesn't exist")
        continue
    # Komodo accepts a plain path as well as a table.
    entries = [entry if isinstance(entry, str) else entry["path"] for entry in config.get("config_files", [])]
    config_files = {normpath(join(directory, entry)) for entry in entries}
    for path in sorted(config_files - files):
        fail(file, f"Stack {name}: {path} is in config_files, but doesn't exist. Remove it from config_files")
    # komodo's other files are examples, applied by hand. Jobs are never deployed: each run pulls the whole repo.
    if name != "komodo" and name not in jobs:
        for path in sorted(files - config_files - set(paths)):
            if path.startswith(f"{directory}/"):
                entry = path.removeprefix(f"{directory}/")
                fail(file, f"Stack {name}: add {entry} to config_files, or changes to {path} won't be deployed")
    used, required = compose_variables(paths)
    if name == "komodo":
        supplied, source, place = {}, KOMODO_ENV[0], f"{' or '.join(map(basename, KOMODO_ENV))}"
        for path in KOMODO_ENV:
            supplied |= env_values(Path(path).read_text(encoding="utf-8"))
    else:
        supplied, source, place = env_values(config.get("environment", "")), file, f"the environment of Stack {name}"
    # These would let Compose fill in the caller's own values, or read files that aren't checked here.
    # Comments count for own_values on purpose, because without_comments also cuts strings that contain " #".
    raw = "\n".join(Path(path).read_text(encoding="utf-8") for path in paths)
    own_values = set(re.findall(r"\$\$|\$\{?(%s)\b" % "|".join(DOCKER_ENV), raw)) - {""}
    # Matched anywhere in the file, because YAML has many ways to write a key. That includes text such as a script.
    other_files = set(re.findall(r"(?<![\w.-])(extends|include)[\"']?\s*:", "\n".join(map(without_comments, paths))))
    if own_values:
        fail(paths[0], f"Rename the variable {listed(own_values)}, because the docker command uses that name itself")
    if other_files:
        fail(
            paths[0],
            f"Remove {listed(other_files)}, and write the services out in full. Files it adds aren't checked. If it is "
            "only text, such as in a script or an inline config, move that to its own file",
        )
    if not own_values and not other_files:
        configs[name] = compose_config(name, paths, required, supplied)
    for variable in sorted(required - set(supplied) - own_values):
        fail(source, f"Add {variable} to {place}. {listed(paths)} needs it and gives it no default")
    # Compose reads COMPOSE_* itself, and a service with env_file can get any variable from Komodo's env file.
    if not any("env_file" in Path(path).read_text(encoding="utf-8") for path in paths):
        for variable in sorted(set(supplied) - used):
            if not variable.startswith("COMPOSE_"):
                fail(source, f"Remove {variable} from {place}, or use it. {listed(paths)} doesn't")

unchecked_files = {path for name in unchecked for path in compose_paths(stacks[name]["config"])}
for path in sorted(files.difference(unchecked_files, *compose_files.values())):
    if re.match(r"(stacks|jobs)/", path) and re.fullmatch(r"(docker-)?compose(\..+)?\.ya?ml", basename(path)):
        fail(path, "No Stack in komodo/ has this file in its run_directory and file_paths. Add one, or delete the file")

# 2. The rules for compose files, from docs/ADDING-AN-APP.md. First-party apps' compose files are in their own repos.
for name, config in configs.items():
    directory, compose_file = normpath(stacks[name]["config"].get("run_directory", "")), compose_files[name][0]
    text = "\n".join(map(without_comments, compose_files[name]))
    # $$ is an escaped $, not a variable, such as in a shell command that prints "image: $$NAME".
    # A YAML tag or anchor, such as !!str or &name, can come before the image.
    variable_images = re.findall(
        r"(?<![\w.-])image[\"']?\s*:\s*(?:[!&]\S*\s+)*[\"']?((?:[^\s,\"'}$]|\$\$)*\$(?!\$)[^\s\"']*)", text
    )
    for image in variable_images:
        fail(compose_file, f"Write the image {image} without variables, so that its version can be checked and updated")
    services = config.get("services", {})
    # Services that run once, such as a migration, and that another service waits for.
    one_off = {
        dependency
        for service in services.values()
        for dependency, options in (service.get("depends_on") or {}).items()
        if options.get("condition") == "service_completed_successfully"
    }
    for service, settings in services.items():

        def broken(message):
            fail(compose_file, f"Service {service}: {message}")

        if settings.get("ports"):
            broken("remove ports. Nothing is published on the server, because Traefik reaches containers by network")
        if settings.get("container_name"):
            broken("remove container_name. Routes and backups use the default name")
        for key in ("privileged", "cap_add", "use_api_socket"):
            if settings.get(key):
                broken(f"remove {key}. It gives the container control of the server")
        # service:<name> is allowed, because that service is in the same file and follows the same rules.
        for key in ("network_mode", "pid", "ipc", "uts", "userns_mode", "cgroup"):
            if re.match("host$|container:", settings.get(key) or ""):
                broken(f"remove {key}: {settings[key]}. It takes away the container's isolation from the server or from another stack")
        mode = settings.get("network_mode") or "none"
        if name in apps and not re.match("(none|host)$|service:|container:", mode):
            broken(f"remove network_mode: {mode}. Traefik finds an app by its default network, {name}_default")
        if settings.get("volumes_from"):
            broken("remove volumes_from, which can pass on the Docker socket. List the volumes it needs instead")

        image = settings.get("image", "")
        if settings.get("build"):
            broken("remove build, and use an image from a registry. The images it builds from aren't checked or updated")
        # Catches variables that aren't on the image's own line. Compose has already filled them in, so the result
        # isn't in the file. No image name has a $, even an escaped one.
        elif "$" in image or not variable_images and not re.search(rf"(?<=[\s\"']){re.escape(image)}(?!\$)", text):
            broken("write its image and version in full, without variables, so that it can be checked and updated")
        elif not pinned(image):
            broken("pin its image to an exact version, such as name:1.2.3, or by digest, such as name:latest@sha256:...")

        restart = settings.get("restart")
        if name in jobs:
            if restart:
                broken("remove restart. A job runs once and exits")
        elif service in one_off:
            if restart in ("always", "unless-stopped"):
                broken(f"remove restart: {restart}. Another service waits for this one to finish")
        elif restart != "unless-stopped":
            broken(
                "set restart: unless-stopped, so that it comes back after a reboot. If it runs once and exits, the "
                "service that needs it should have it in depends_on with condition: service_completed_successfully"
            )

        for mount in settings.get("volumes") or []:
            path, target = host_path(config, mount), mount["target"]
            if path in SOCKET_PATHS:
                if path != SOCKET or (name, service) not in SOCKET_SERVICES:
                    broken(f"remove the mount at {target}. It includes the Docker socket, which controls the server")
            elif path and name in apps and not f"{path}/".startswith(f"/srv/data/{name}/"):
                # A folder of config files in this repo is fine. An untracked one, such as ./data, is not.
                local = path.removeprefix(f"{os.getcwd()}/")
                if not f"{local}/".startswith(f"{directory}/") or not any(file.startswith(f"{local}/") for file in files):
                    broken(
                        f"change the mount at {target}. Use a named volume or a path under /srv/data/{name}/, set in "
                        "the Stack's environment. For config files in this repo, mount their directory, not the files"
                    )

        if name in apps and networks(config, service) - {f"{name}_default"}:
            broken(f"remove networks. Traefik finds an app by its default network, {name}_default")

# 3. The Procedures that deploy stacks. A first-party app with deploy = false has been stopped on purpose.
for procedure, expected, meaning in [
    ("homelab-stacks", own - jobs - {"komodo"}, "every Stack from this repo except komodo and job-*"),
    ("cd-poll", {name for name in first_party if stacks[name].get("deploy")}, "every first-party app with deploy = true"),
]:
    pattern = {
        name.strip()
        for stage in resources["procedure"][procedure]["config"]["stage"]
        for execution in stage["executions"]
        for name in re.split(r"[,\n]", execution["execution"]["params"].get("pattern", ""))
        if name.strip()
    } - unchecked
    if expected - pattern:
        fail(PROCEDURES, f"Add {listed(expected - pattern)} to the pattern in {procedure}, which has {meaning}")
    if pattern - expected:
        fail(PROCEDURES, f"Remove {listed(pattern - expected)} from the pattern in {procedure}, which only has {meaning}")
    if procedure == "cd-poll":
        scheduled = resources["procedure"][procedure]["config"]["schedule_enabled"]
        if expected and not scheduled:
            fail(PROCEDURES, "Set schedule_enabled = true in cd-poll, or first-party apps won't be deployed")
        if scheduled and not first_party and not unchecked:
            fail(PROCEDURES, "Set schedule_enabled = false in cd-poll, because there are no first-party apps")

homelab_deploy = resources["procedure"]["homelab-deploy"]["config"]["stage"]
sync_stages, stacks_stages = (
    [number for number, stage in enumerate(homelab_deploy) if any(item["execution"]["params"].get(key) == name for item in stage["executions"])]
    for key, name in [("sync", "homelab"), ("procedure", "homelab-stacks")]
)
# The executions of one stage run at the same time, so it has to be a later stage.
if not sync_stages or not stacks_stages or min(stacks_stages) <= max(sync_stages):
    fail(PROCEDURES, "In homelab-deploy, run homelab-stacks in a later stage than the homelab sync, or changed stacks won't be deployed")

# 4. Routes. An app's own route is added after its Stack and removed before it, so an app needs no route here.
reserved = {name: TERRAFORM for name in apps}
traefik = networks(configs["ingress"], "traefik") if configs.get("ingress") else set()
# Stacks whose compose file couldn't be read or checked, which has already been reported.
unread = tuple(f"{name}-" for name in own | unchecked if not configs.get(name))
containers = {
    f"{name}-{service}-1": networks(config, service) for name, config in configs.items() for service in config.get("services", {})
}
for path in sorted(files):
    if path.startswith(f"{ROUTES}/") and dirname(path) != ROUTES:
        fail(path, f"Move it to {ROUTES}/. Traefik reads subfolders too, but the checks on routes don't")
    if dirname(path) != ROUTES:
        continue
    text = without_comments(path)
    # The allowlist in ingress-only.yml only covers HTTP requests to web. Traefik ignores the case of these names.
    if re.search(r"(?im)^(?:[\"']?(?:tcp|udp)[\"']?\s*:|\s*\[+\s*(?:tcp|udp)\b)", text):
        fail(path, "Remove its tcp or udp section. The ingress-only allowlist doesn't cover it, so apps could reach it")
    for value in re.findall(r"(?i)\bentryPoints[\"']?\s*[:=]\s*(\[[^\]]*\]|(?:-\s*\S+\s*)+|\S+)", text):
        if set(re.findall(r"[\w-]*\w", value)) != {"web"}:
            fail(path, "Use only the web entry point, which the ingress-only allowlist covers")
    if not re.search(r"\brule\b", text):
        continue
    route = basename(path).rsplit(".", 1)[0]
    hosts = set(re.findall(r'`([\w-]+)\.\{\{\s*env "DOMAIN"\s*\}\}`', text))
    reserved |= dict.fromkeys(hosts | {route})
    if route not in hosts:
        fail(path, f'It has no rule for its own name. Expected Host(`{route}.{{{{ env "DOMAIN" }}}}`)')
    for container in re.findall(r"""\burl\s*[:=]\s*["']?\w+://([^:/\s"']+)""", text):
        joined = containers.get(container)
        if joined is None and container.startswith(unread):
            continue
        if joined is None:
            # A first-party app's services aren't in this repo.
            joined = {f"{name}_default" for name in first_party if re.fullmatch(f"{re.escape(name)}-.+-1", container)}
            if not joined:
                fail(path, f"{container} isn't a container of any Stack. Its name should be <stack>-<service>-1")
        elif not joined:
            fail(path, f"Traefik can't reach {container}, because its network_mode keeps it off every network")
        if joined and traefik and not joined & traefik:
            fail("stacks/ingress/compose.yaml", f"Add {listed(joined)} to traefik's networks, or it can't reach {container}")
for network in sorted(traefik):
    if network.endswith("_default") and network.removesuffix("_default") not in stacks:
        fail("stacks/ingress/compose.yaml", f"Remove {network}: no Stack creates it, so ingress couldn't deploy")

entry_points = re.search(r"(?m)^entryPoints:[ ]*\n((?:[ ]+.*\n|[ ]*\n)*)", without_comments("stacks/ingress/traefik/traefik.yml"))
if not entry_points or re.findall(r"(?m)^  (\S+):", entry_points[1]) != ["web"]:
    fail("stacks/ingress/traefik/traefik.yml", "Define web as the only entry point. The ingress-only allowlist covers no other")

# Traefik trusts and accepts only the ingress network's subnet, which is written in three files.
if configs.get("komodo"):
    subnets = {item["subnet"] for item in configs["komodo"]["networks"]["ingress"]["ipam"]["config"]}
    for path in ("stacks/ingress/traefik/traefik.yml", f"{ROUTES}/ingress-only.yml"):
        ranges = set(re.findall(r"[\w.:]+/\d+\b", without_comments(path))) if path in files else set()
        if ranges != subnets:
            fail(path, f"Its only address range should be {listed(subnets)}, the ingress network's in stacks/komodo/compose.yaml")

match = re.search(
    r'setintersection\(var\.existing_subdomains, \[([^\]]*)\].*?error_message\s*=\s*"([^"]*)"',
    Path(TERRAFORM).read_text(encoding="utf-8"),
    re.S,
)
if not match:
    fail(TERRAFORM, "Can't find the reserved list in existing_subdomains. Update scripts/check-config.py if it moved")
else:
    for place, text in [("the reserved list in existing_subdomains", match[1]), ("its error message", match[2])]:
        absent = set(reserved) - set(re.findall(r"[\w-]+", text))
        if absent:
            fail(TERRAFORM, f"Add {listed(absent)} to {place}")

# 5. Komodo variables. An app's own are named <APP>_<KEY>, and aren't in the table.
table = Path(SETUP).read_text(encoding="utf-8").partition("### Platform variables\n")[2].partition("\n#")[0]
documented = set(re.findall(r"^\| `(\w+)`", table, re.M))
prefixes = tuple(name.upper().replace("-", "_") + "_" for name in apps | unchecked)
undocumented = {}
for items in resources.values():
    for item in items.values():
        for text in strings(item):
            for variable in re.findall(r"\[\[\s*(\w+)\s*\]\]", text):
                if variable not in documented and not variable.startswith(prefixes):
                    undocumented[variable] = item["file"]
for variable, file in sorted(undocumented.items()):
    fail(file, f"Add {variable} to the platform variables table in {SETUP}, or name it <APP>_<KEY> if it belongs to an app")

# 6. Grafana's dashboards and alert rules, which only refer to datasources in this repo.
provisioned = {
    uid
    for path in files
    if path.startswith(f"{PROVISIONING}/datasources/")
    for uid in re.findall(r"(?m)^[ \t-]*uid:\s*[\"']?([\w-]+)", without_comments(path))
}
# Grafana's own. __expr__, or -100 in old files, is for expressions.
provisioned |= {"__expr__", "-100", "grafana", "-- Grafana --", "-- Mixed --", "-- Dashboard --"}
dashboards = {}
for path in sorted(files):
    if path.startswith(f"{PROVISIONING}/alerting/"):
        used = set(re.findall(r"datasourceUid:\s*[\"']?([\w-]+)", without_comments(path)))
    elif path.startswith(f"{PROVISIONING}/dashboards/") and path.endswith(".json"):
        try:
            dashboard = json.loads(Path(path).read_text(encoding="utf-8"), parse_constant=not_json)
        except ValueError as error:
            fail(path, f"It isn't valid JSON: {error}")
            continue
        uid = dashboard.get("uid") if isinstance(dashboard, dict) else None
        if not uid:
            fail(path, "Give the dashboard a uid, or its address changes whenever Grafana's data is lost")
        elif uid in dashboards:
            fail(path, f"Change the uid {uid}, which {dashboards[uid]} already has")
        dashboards.setdefault(uid, path)
        sources = set(map(str, datasources(dashboard)))
        used = sources - {"None", ""}
        if used != sources:
            fail(path, f"Give every datasource in it a uid, from {PROVISIONING}/datasources. At least one has none")
    else:
        continue
    # A dashboard can also let the viewer choose, with a variable.
    unknown = {uid for uid in used - provisioned if not uid.startswith("$")}
    if unknown:
        fail(path, f"No datasource in {PROVISIONING}/datasources has the uid {listed(unknown)}")

if not failed:
    print("Everything agrees, the compose files follow the rules, and the dashboards can be read")
sys.exit(failed)
