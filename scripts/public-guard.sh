#!/usr/bin/env bash
# Fails if a value listed in .public-guard appears in a tracked or staged file.
# Runs as a pre-commit hook and in CI. See docs/SETUP.md.
# Never prints the values: matches are reported by their line in .public-guard.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

if [ ! -f .public-guard ]; then
  # The file is never committed, so CI has nothing to compare against.
  if [ -n "${CI:-}" ]; then
    echo "public-guard: no .public-guard file in CI, skipped"
    exit 0
  fi
  echo "public-guard: .public-guard not found, see docs/SETUP.md" >&2
  exit 1
fi

# Runs a grep command. Returns 1 for no match, and exits on a real error.
search() {
  local rc=0
  "$@" || rc=$?
  if [ "$rc" -gt 1 ]; then
    echo "public-guard: search failed" >&2
    exit 2
  fi
  return "$rc"
}

values=()
lines=()
line_number=0
while IFS= read -r value || [ -n "$value" ]; do
  line_number=$((line_number + 1))
  # Trim surrounding whitespace, including a Windows line ending.
  value="${value#"${value%%[![:space:]]*}"}"
  value="${value%"${value##*[![:space:]]}"}"
  case "$value" in '' | '#'*) continue ;; esac
  values+=("$value")
  lines+=("$line_number")
done < .public-guard

if [ "${#values[@]}" -eq 0 ]; then
  echo "public-guard: .public-guard has no values, see docs/SETUP.md" >&2
  exit 1
fi

# Check paths first, so that no path containing a value is printed below.
paths=$(git -c core.quotePath=false ls-files --cached)
failed=0
for i in "${!values[@]}"; do
  if search grep -qiF -e "${values[$i]}" <<< "$paths"; then
    echo "public-guard: value on line ${lines[$i]} of .public-guard is in a file name" >&2
    failed=1
  fi
done
[ "$failed" -eq 0 ] || exit 1

# --cached searches the index, which is what will be committed.
for i in "${!values[@]}"; do
  if search git grep --cached -qiF -e "${values[$i]}"; then
    echo "public-guard: value on line ${lines[$i]} of .public-guard is in:" >&2
    git grep --cached -liF -e "${values[$i]}" | sed 's/^/  /' >&2
    failed=1
  fi
done
exit "$failed"
