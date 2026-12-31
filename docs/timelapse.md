# Timelapse

Unanchored can save pictures from the M5's built-in camera during a print
and join them into a video. The M5C has no camera.

**No real print has been captured yet.** Tests use made-up frames and a
simulated camera. One test makes a real video with FFmpeg from test
pictures.

Nothing is sent to the printer.

## How it works

1. Open the camera view on the dashboard.
2. Under **Timelapse**, pick a mode and press **Start saving frames**.
   Confirm that frames may be saved on this computer.
3. Keep the camera view open while the print runs.
4. Press **Stop**, then **Make video**. Download the video from the row, or
   find it at `data/timelapse/<start time>/timelapse.mp4`.

| Mode | Keeps |
|---|---|
| One frame every N seconds | A frame every 2 to 600 seconds |
| One frame per reported layer | A frame each time the printer reports a new layer number. Needs Monitor on |

## What to know

- **Frames only arrive while the camera view is open.** The capture never
  opens the camera itself. Close the tab and the capture waits, with a gap
  in the video.
- The camera cannot be open during a file transfer. That rule is unchanged,
  so a capture cannot overlap an upload either. Send the file first, then
  open the camera.
- The head is not parked for a frame. The link cannot time a picture to the
  head position, so the head shows wherever it is.
- A capture stops by itself when the print ends, if Monitor saw the end. It
  also stops at 3000 frames.
- Frames are about 960 pixels wide, as the camera view shows them.
- Capture is refused with less than 1 GB of free disk space, and with 50
  timelapses already stored.
- **Delete** removes the frames and the video of one timelapse after you
  confirm. Other files you put in that folder are left alone.
- The video is 30 frames per second, made by FFmpeg on this computer.
  It is H.264 from libx264 when your FFmpeg has it. The desktop app's
  FFmpeg has no libx264 (that would make it GPL), so it uses the H.264
  encoder built into macOS (VideoToolbox). An FFmpeg with neither makes
  MPEG-4 Part 2. Without FFmpeg, frames are still saved.
- The Linux app makes VP9 video, still in an `.mp4` file, because Linux has no
  H.264 encoder of its own. Browsers, VLC and mpv play it. QuickTime Player
  does not, and some phones, TVs and video editors may refuse it.

Frames are pictures of your room. They stay in `data/timelapse`, which Git
ignores. Nothing uploads them.

## Not verified

- Capture from a real M5 camera stream.
- Per-layer mode on a real printer. It depends on the layer notice (MQTT
  1052), which has not been seen from hardware.
- A whole-print capture and the size of its video.
- The desktop app's VideoToolbox encode on a real macOS 12 machine, on real
  Intel hardware (only Rosetta on Apple silicon was tried), and on a Mac
  without a hardware H.264 encoder. Such a Mac should fall back to software
  encoding, or to MPEG-4 if VideoToolbox still refuses.

## Manual checklist for an M5

1. Send a short print and start it.
2. Open the camera. Start a timelapse with a 5 second interval.
3. After a minute, check that the frame count on the page goes up.
4. Try to send another file. Expect the transfer to be refused while the
   camera is open.
5. Let the print finish with Monitor on. Note whether the capture stopped
   by itself.
6. Press **Make video**. Download and play it. Note the length and whether
   the pictures are in order.
7. On another print, try **One frame per reported layer** with Monitor on.
   Note whether the frame count follows the layers.
8. Delete one timelapse. Check its folder is gone from `data/timelapse`.
