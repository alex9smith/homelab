#!/usr/bin/env python3
"""Fails if the files that have to change together, such as when adding an app, disagree.

Runs in CI. Run it locally with Python 3.11 or newer and Docker Compose. It only reads the repo.
It never prints the value of a variable, only its name.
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
KOMODO_ENV = ["stacks/komodo/core.env.example", "stacks/komodo/periphery.env.example"]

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


def env_names(text):
    """The names in a Komodo environment or an env file. Komodo accepts = and : as separators."""
    return set(re.findall(r"^[ \t]*(?:-[ \t]*)?(\w+)[ \t]*[=:]", text, re.M))


def without_comments(path):
    """The text of a YAML file without its comments."""
    return re.sub(r"(?m)(^|\s)#.*$", "", Path(path).read_text(encoding="utf-8"))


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


def compose_config(stack, paths, variables):
    """The compose files as Docker Compose reads them, with dummy values like those in validate.yml."""
    dummies = {name: "/tmp/dummy" if re.search("(ROOT|DIR|DIRECTORY|PATH|LOCATION)$", name) else "1" for name in variables}
    command = ["docker", "compose", "--project-name", stack, "--profile", "*"]
    for path in paths:
        command += ["--file", path]
    result = subprocess.run(
        [*command, "config", "--format", "json"], capture_output=True, text=True, env=os.environ | dummies
    )
    if result.returncode:
        # Compose's own message isn't shown, because it could quote a value from the environment or a .env file.
        fail(paths[0], "docker compose can't read it. Run docker compose config on it to see why")
        return {}
    return json.loads(result.stdout)


def networks(config, service):
    """The full names of the networks a service joins."""
    return {config["networks"][name]["name"] for name in config["services"][service].get("networks") or {}}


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
own = {name for name, stack in stacks.items() if stack["config"].get("repo") == this_repo}
jobs = {name for name in stacks if name.startswith("job-")}
first_party = set(stacks) - own - jobs
apps = first_party | {name for name in own if stacks[name]["config"].get("run_directory", "").startswith("stacks/apps/")}

# 1. Each Stack's files, config_files and variables.
compose_files = set()
configs = {}
for name in sorted(own):
    file, config = stacks[name]["file"], stacks[name]["config"]
    directory = normpath(config.get("run_directory", ""))
    if not any(path.startswith(f"{directory}/") for path in files):
        fail(file, f"Stack {name}: its run_directory, {directory}, has no files in this repo")
        continue
    paths = [normpath(join(directory, path)) for path in config.get("file_paths") or ["compose.yaml"]]
    compose_files.update(paths)
    missing = [path for path in paths if path not in files]
    if missing:
        fail(file, f"Stack {name}: {listed(missing)} is in file_paths, but doesn't exist")
        continue
    config_files = {normpath(join(directory, entry["path"])) for entry in config.get("config_files", [])}
    for path in sorted(config_files - files):
        fail(file, f"Stack {name}: {path} is in config_files, but doesn't exist. Remove it from config_files")
    # komodo's other files are examples, applied by hand. Jobs are never deployed: each run pulls the whole repo.
    if name != "komodo" and name not in jobs:
        for path in sorted(files - config_files - set(paths)):
            if path.startswith(f"{directory}/"):
                entry = path.removeprefix(f"{directory}/")
                fail(file, f"Stack {name}: add {entry} to config_files, or changes to {path} won't be deployed")
    used, required = compose_variables(paths)
    configs[name] = compose_config(name, paths, required)
    if name == "komodo":
        supplied, source, place = set(), KOMODO_ENV[0], f"{' or '.join(map(basename, KOMODO_ENV))}"
        for path in KOMODO_ENV:
            supplied |= env_names(Path(path).read_text(encoding="utf-8"))
    else:
        supplied, source, place = env_names(config.get("environment", "")), file, f"the environment of Stack {name}"
    for variable in sorted(required - supplied):
        fail(source, f"Add {variable} to {place}. {listed(paths)} needs it and gives it no default")
    # Compose reads COMPOSE_* itself, and a service with env_file can get any variable from Komodo's env file.
    if not any("env_file" in Path(path).read_text(encoding="utf-8") for path in paths):
        for variable in sorted(supplied - used):
            if not variable.startswith("COMPOSE_"):
                fail(source, f"Remove {variable} from {place}, or use it. {listed(paths)} doesn't")

for path in sorted(files - compose_files):
    if re.match(r"(stacks|jobs)/", path) and re.fullmatch(r"(docker-)?compose(\..+)?\.ya?ml", basename(path)):
        fail(path, "No Stack in komodo/ has this file in its run_directory and file_paths. Add one, or delete the file")

# 2. The Procedures that deploy stacks. A first-party app with deploy = false has been stopped on purpose.
for procedure, expected, meaning in [
    ("homelab-deploy", own - jobs - {"komodo"}, "every Stack from this repo except komodo and job-*"),
    ("cd-poll", {name for name in first_party if stacks[name].get("deploy")}, "every first-party app with deploy = true"),
]:
    pattern = {
        name.strip()
        for stage in resources["procedure"][procedure]["config"]["stage"]
        for execution in stage["executions"]
        for name in re.split(r"[,\n]", execution["execution"]["params"].get("pattern", ""))
        if name.strip()
    }
    if expected - pattern:
        fail(PROCEDURES, f"Add {listed(expected - pattern)} to the pattern in {procedure}, which has {meaning}")
    if pattern - expected:
        fail(PROCEDURES, f"Remove {listed(pattern - expected)} from the pattern in {procedure}, which only has {meaning}")
    if procedure == "cd-poll":
        scheduled = resources["procedure"][procedure]["config"]["schedule_enabled"]
        if expected and not scheduled:
            fail(PROCEDURES, "Set schedule_enabled = true in cd-poll, or first-party apps won't be deployed")
        if scheduled and not first_party:
            fail(PROCEDURES, "Set schedule_enabled = false in cd-poll, because there are no first-party apps")

# 3. Routes. An app's own route is added after its Stack and removed before it, so an app needs no route here.
reserved = {name: TERRAFORM for name in apps}
traefik = networks(configs["ingress"], "traefik") if configs.get("ingress") else set()
containers = {
    f"{name}-{service}-1": networks(config, service) for name, config in configs.items() for service in config.get("services", {})
}
for path in sorted(files):
    if dirname(path) != ROUTES:
        continue
    text = without_comments(path)
    if not re.search(r"\brule\b", text):
        continue
    route = basename(path).rsplit(".", 1)[0]
    hosts = set(re.findall(r'`([\w-]+)\.\{\{\s*env "DOMAIN"\s*\}\}`', text))
    reserved |= dict.fromkeys(hosts | {route})
    if route not in hosts:
        fail(path, f'It has no rule for its own name. Expected Host(`{route}.{{{{ env "DOMAIN" }}}}`)')
    for container in re.findall(r"""\burl\s*[:=]\s*["']?\w+://([^:/\s"']+)""", text):
        joined = containers.get(container)
        if joined is None:
            # A first-party app's services aren't in this repo.
            joined = {f"{name}_default" for name in first_party if re.fullmatch(f"{re.escape(name)}-.+-1", container)}
        if not joined:
            fail(path, f"{container} isn't a container of any Stack. Its name should be <stack>-<service>-1")
        elif traefik and not joined & traefik:
            fail("stacks/ingress/compose.yaml", f"Add {listed(joined)} to traefik's networks, or it can't reach {container}")
for network in sorted(traefik):
    if network.endswith("_default") and network.removesuffix("_default") not in stacks:
        fail("stacks/ingress/compose.yaml", f"Remove {network}: no Stack creates it, so ingress couldn't deploy")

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

# 4. Komodo variables. An app's own are named <APP>_<KEY>, and aren't in the table.
table = Path(SETUP).read_text(encoding="utf-8").partition("### Platform variables\n")[2].partition("\n#")[0]
documented = set(re.findall(r"^\| `(\w+)`", table, re.M))
prefixes = tuple(name.upper().replace("-", "_") + "_" for name in apps)
undocumented = {}
for items in resources.values():
    for item in items.values():
        for text in strings(item):
            for variable in re.findall(r"\[\[\s*(\w+)\s*\]\]", text):
                if variable not in documented and not variable.startswith(prefixes):
                    undocumented[variable] = item["file"]
for variable, file in sorted(undocumented.items()):
    fail(file, f"Add {variable} to the platform variables table in {SETUP}, or name it <APP>_<KEY> if it belongs to an app")

if not failed:
    print("Everything agrees")
sys.exit(failed)
