#!/bin/bash
# go.sh <episode> <display>
cd /root/vid; . ./desk.sh $((20 + 10#${1//[^0-9]/}))
export QT_SCALE_FACTOR=1.6 XCURSOR_THEME=DMZ-White XCURSOR_SIZE=40 PATH=/root/.local/bin:$PATH
cd /home/user/Projects; timeout ${3:-900} /root/.local/share/boardwave/venv/bin/python /root/vid/rec.py /root/vid/ep/$1.py /root/vid/raw/$1 2>&1 | grep -v "^$" | tail -20
kill %1 %2 2>/dev/null; sleep 1
