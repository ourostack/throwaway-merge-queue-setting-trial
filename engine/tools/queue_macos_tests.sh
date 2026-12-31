#!/bin/bash
sleep 45
n=$(grep -rlx flaky engine/c | head -1)
if [ -n "$n" ] && [ ! -e /tmp/flaked ]; then touch /tmp/flaked; echo "test b::flaky ... FAILED"; exit 101; fi
if grep -rqx mac-fails engine/c; then echo "test a::broken ... FAILED"; exit 101; fi
