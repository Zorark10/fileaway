# Render serves a synthetic robots.txt while asleep. Never probe the API.
set -eu
if [[ $(date -u +%F) > 2026-12-26 ]]; then exit 0; fi
body=$(mktemp)
trap 'rm -f "$body"' EXIT
state=unknown
if result=$(curl -sS --max-time 8 -o "$body" -w '%{http_code}:%header{x-render-origin-server}' https://fileaway-api.onrender.com/robots.txt); then
  if [[ "$result" == "200:" && $(tr -d '[:space:]' < "$body") == 'User-agent:*Disallow:/' ]]; then
    state=asleep
  elif [[ "$result" == "404:uvicorn" ]]; then
    state=awake
  fi
fi
echo "state=$state" >> "$GITHUB_OUTPUT"
echo "Render observation: $state" >> "$GITHUB_STEP_SUMMARY"
