# BoardWave tutorial videos

This branch holds only the videos, so that downloading the program stays quick. The [list with lengths and captions](https://github.com/Krishnawa/boardwave/blob/main/docs/videos/README.md) is on the main branch.

The full tutorial is these 13 videos joined together. At 132 MB it is over GitHub's limit for one file. To make it from this folder without losing quality:

    for f in [0-9]*.mp4; do echo "file '$f'"; done > list.txt
    ffmpeg -f concat -i list.txt -c copy BoardWave-full-tutorial.mp4
