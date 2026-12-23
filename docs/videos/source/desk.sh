#!/bin/bash
# desk.sh <display> : a clean desktop to record on
Xvfb :$1 -screen 0 2560x1440x24 +extension GLX >/tmp/x$1.log 2>&1 &
export DISPLAY=:$1; for i in $(seq 60); do xset q >/dev/null 2>&1 && break; sleep .5; done; export XCURSOR_THEME=DMZ-White XCURSOR_SIZE=40
xsetroot -solid '#111214' -cursor_name left_ptr
openbox --config-file /root/vid/openbox.xml >/tmp/o$1.log 2>&1 &
sleep .7
