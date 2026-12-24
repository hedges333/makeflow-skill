# Screen Capture and Webcam Overlay Setup (Debian 13 Trixie)

This guide covers open-source tools on Debian 13 Trixie (`trixie/main`) with MATE on X11. Use them to record screen walkthroughs with a picture-in-picture webcam overlay and voice narration for dev.to articles.

## Option 1: OBS Studio (Recommended)

OBS Studio is the open-source standard for walkthrough recordings. It provides scene layouts, webcam cropping, and real-time audio noise suppression.

### Install

```bash
sudo apt update && sudo apt install obs-studio
```

Debian 13 Trixie packages `obs-studio` `30.2.3`.

### Picture-in-Picture Setup

1. Launch OBS Studio and run the Auto-Configuration Wizard.
2. Select **Optimize just for recording, I will not be streaming**.
3. Open the **Sources** panel and click `+`.
4. Add **Screen Capture (XSHM)** for a full monitor, or add **Window Capture (Xcomposite)** for a single terminal or editor window.
5. Click `+` again and add **Video Capture Device (V4L2)** above the screen source for the webcam.
6. Drag a corner handle on the webcam preview to resize and move it into a corner.
7. Hold **Alt** and drag any edge of the webcam box to crop excess background.
8. Verify your microphone appears in the **Audio Mixer**. Add **Audio Input Capture** if the microphone is missing.
9. Click the gear icon next to the microphone, open **Filters**, click `+`, and add **Noise Suppression (RNNoise)**.

### Crash-Safe Recording Format

1. Open **Settings → Output → Recording**.
2. Set **Recording Format** to **Matroska Video (`.mkv`)**. MKV files remain intact if a crash occurs.
3. Open **Settings → Advanced → Recording**.
4. Enable **Automatically remux to mp4**. OBS creates a ready-to-upload `.mp4` file immediately after you stop recording.

## Option 2: vokoscreenNG (Lighter Alternative)

Use `vokoscreen-ng` if you prefer a minimal point-and-click recorder without scenes or audio filters.

```bash
sudo apt update && sudo apt install vokoscreen-ng
```

Debian 13 Trixie packages `vokoscreen-ng` `4.4.0`. It supports screen capture, microphone audio, and a floating webcam overlay window.

## Post-Processing and Publishing to dev.to

- **Trimming and editing:** Install `kdenlive` from `trixie/main` to cut pauses or mistakes.
- **Hosting and embedding:** dev.to does not host long `.mp4` video uploads directly. Upload the final `.mp4` file to YouTube, PeerTube, or Vimeo. Embed a YouTube video inside a dev.to article with the Liquid tag:

```liquid
{% youtube VIDEO_ID %}
```
