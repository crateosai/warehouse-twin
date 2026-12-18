# Run the live pick demo

Use Node.js 22.18 or later. The standard viewer build hides the live entry point. The `build:live` command below sets `VITE_TWIN_ENABLE_LIVE=true` for the viewer build. The gateway still requires protected credentials.

From an extracted live release, set these paths in a shell.

```sh
live_static="$PWD"
live_gateway="$PWD/gateway/main.mjs"
live_feeder="$PWD/gateway/feed.mjs"
```

If your download only contains the standard or study viewer, build the live
viewer and gateway from source. From the checkout root, install the Node
dependencies and use Python 3.11 with the pinned generator dependencies.
Pass that interpreter explicitly when preparing the synthetic shifts.

```sh
npm ci
python3.11 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r generator/requirements.txt
PYTHON=.venv/bin/python npm run prepare:demo
npm run build:live
live_static="$PWD/app/dist"
live_gateway="$PWD/.local/live-gateway/main.js"
live_feeder="$PWD/.local/live-feeder/feed-live.js"
```

Start the gateway on localhost with a fresh SQLite database and separate demo credentials. Keep this shell open while you run the demo.

```sh
export TWIN_LIVE_STATIC="$live_static"
export TWIN_LIVE_FACILITY="$live_static/dataset/facility.json"
export TWIN_LIVE_STATE="$(mktemp -d)/live.sqlite"
export TWIN_LIVE_SOURCE_ID=synthetic-wms
export TWIN_LIVE_READER_TOKEN="$(node -p 'require("node:crypto").randomBytes(32).toString("hex")')"
export TWIN_LIVE_PRODUCER_TOKEN="$(node -p 'require("node:crypto").randomBytes(32).toString("hex")')"
node "$live_gateway" &
live_gateway_pid=$!
printf 'Reader token %s\n' "$TWIN_LIVE_READER_TOKEN"
```

Open [Live picks at DC-01](http://127.0.0.1:8787/?live=DC-01) and connect with the reader token. Once the empty warehouse view appears, start the feeder from the same shell.

```sh
node "$live_feeder" http://127.0.0.1:8787 "$TWIN_LIVE_FACILITY" --events 1000 --rate 10
```

Select a zone and pick face in the 3D warehouse to inspect a confirmation. Pause and rewind while the feeder continues, then return to live. Once the feeder stops, watch the source freshness indicator as the last check-in ages. Use **Shift replay** to play the recorded shift through the same 3D viewer.

Stop the gateway with `kill "$live_gateway_pid"`. The database remains in the path printed by `printf '%s\n' "$TWIN_LIVE_STATE"`.

The packaged demo uses synthetic data. For an authorized deployment, supply the matching facility and credentials from protected storage, use a persistent state directory, and terminate HTTPS at an authenticated reverse proxy. The reference gateway binds to loopback.
