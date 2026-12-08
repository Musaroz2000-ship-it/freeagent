#!/usr/bin/env bash
cd "$(dirname "$0")"
for port in 12000 12001; do
  ( while true; do python3 -m http.server "$port" --bind 0.0.0.0 >/tmp/neoncity-$port.log 2>&1; sleep 1; done ) &
done
wait
