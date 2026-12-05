# Test fixtures

Tiny silent audio files (half a second each, no tags) used by `tests/test_tags.py`.
Tests copy them into a temporary folder, write tags into the copy with mutagen, and
read them back, so these originals are never changed.

They were made once with [ffmpeg](https://ffmpeg.org/), which isn't needed to run the
tests:

```
FF="ffmpeg -f lavfi -i anullsrc=r=8000:cl=mono -t 0.5 -map_metadata -1 -fflags +bitexact -flags:a +bitexact"
$FF -c:a libmp3lame -b:a 8k silent.mp3
$FF -c:a aac -b:a 8k -f mp4 silent.m4b
$FF -c:a flac silent.flac
$FF -c:a libopus -b:a 6k silent.opus
```
