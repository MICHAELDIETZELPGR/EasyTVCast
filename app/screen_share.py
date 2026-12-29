"""Turns this computer's screen and sound into a live stream (HLS) that a TV can play."""
import subprocess, sys, threading, time
from pathlib import Path

WINDOWS = sys.platform == "win32"
NO_WINDOW = {"creationflags": 0x08000000} if WINDOWS else {}


def monitors():
    """[(left, top, width, height)] for each screen, in real pixels."""
    if not WINDOWS:
        return []
    import ctypes
    from ctypes import wintypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except OSError:
        pass
    found = []
    kind = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC,
                              ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def seen(_monitor, _dc, rect, _data):
        r = rect.contents
        found.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
        return True
    ctypes.windll.user32.EnumDisplayMonitors(None, None, kind(seen), 0)
    return found


def video_inputs(index):
    """Ways to capture a screen, best first: (input arguments, first filter)."""
    ways = [(["-f", "lavfi", "-i", f"ddagrab=output_idx={index}:framerate=30"], "hwdownload,format=bgra,")]
    screens = monitors()
    if index < len(screens):
        x, y, w, h = screens[index]
        ways.append((["-f", "gdigrab", "-framerate", "30", "-offset_x", str(x), "-offset_y", str(y),
                      "-video_size", f"{w}x{h}", "-i", "desktop"], ""))
    return ways


class SystemSound:
    """What the computer is playing, captured with WASAPI loopback."""

    def __init__(self):
        import pyaudiowpatch as pa
        self.pa = pa.PyAudio()
        self.buffer, self.lock = bytearray(), threading.Lock()
        try:
            dev = self.pa.get_default_wasapi_loopback()
            self.rate, self.channels = int(dev["defaultSampleRate"]), int(dev["maxInputChannels"])

            def heard(data, _frames, _time, _status):
                with self.lock:
                    self.buffer += data
                return None, pa.paContinue
            self.stream = self.pa.open(format=pa.paInt16, channels=self.channels, rate=self.rate, input=True,
                                       input_device_index=dev["index"], frames_per_buffer=self.rate // 50,
                                       stream_callback=heard)
        except Exception:
            self.pa.terminate()
            raise

    def take(self, count, keep):
        """Up to `count` bytes, first dropping anything older than `keep` bytes beyond that."""
        with self.lock:
            extra = len(self.buffer) - count - keep
            if extra > 0:
                del self.buffer[:extra - extra % (2 * self.channels)]
            data = bytes(self.buffer[:count])
            del self.buffer[:count]
            return data

    def close(self):
        try:
            self.stream.stop_stream()
            self.stream.close()
        finally:
            self.pa.terminate()


def feed_sound(sound, proc):
    """Send sound to ffmpeg in step with the clock. Windows delivers nothing while the
    computer is silent, so gaps are filled with silence to keep picture and sound together."""
    frame = 2 * sound.channels
    per_sec = sound.rate * frame
    late, spare = per_sec // 16, per_sec // 5
    try:
        # This is bigger than the pipe, so it returns once ffmpeg has the screen open and
        # starts reading. That moment is time zero for both picture and sound.
        lead = b"\0" * (131072 // frame * frame)
        proc.stdin.write(lead)
        start, written = time.monotonic(), len(lead)
        while proc.poll() is None:
            time.sleep(0.02)
            due = int((time.monotonic() - start) * sound.rate) * frame - written
            if due <= 0:
                sound.take(0, 0)
                continue
            data = sound.take(due, spare)
            if due - len(data) > late:
                data += b"\0" * (due - len(data))
            if data:
                proc.stdin.write(data)
                written += len(data)
    except (OSError, ValueError):
        pass                                     # ffmpeg was stopped
    finally:
        sound.close()


def start(ffmpeg, folder, index, log):
    """Start streaming into `folder`. Returns (process, has_sound), or (None, False) on failure."""
    for source, first in video_inputs(index):
        try:
            sound = SystemSound()
        except Exception as e:
            sound = None
            log.write(f"No sound capture: {e!r}\n".encode())
        args = [ffmpeg, "-hide_banner", "-loglevel", "warning", "-nostats", "-y",
                "-thread_queue_size", "64", *source]
        if sound:
            args += ["-thread_queue_size", "512", "-f", "s16le", "-ar", str(sound.rate),
                     "-ac", str(sound.channels), "-i", "pipe:0"]
        args += ["-map", "0:v", *(["-map", "1:a", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2"]
                                  if sound else []),
                 "-vf", first + "scale=1920:1080:force_original_aspect_ratio=decrease:out_color_matrix=bt709"
                 ":out_range=tv,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p",
                 "-r", "30", "-c:v", "libx264", "-preset", "superfast", "-tune", "zerolatency",
                 "-crf", "22", "-maxrate", "8M", "-bufsize", "8M", "-g", "30", "-sc_threshold", "0",
                 "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                 "-f", "hls", "-hls_time", "1", "-hls_list_size", "8", "-hls_delete_threshold", "6",
                 "-hls_flags", "delete_segments+independent_segments+omit_endlist",
                 "-hls_segment_filename", str(Path(folder) / "s%d.ts"), str(Path(folder) / "live.m3u8")]
        log.write((" ".join(args) + "\n").encode())
        log.flush()
        proc = subprocess.Popen(args, stdin=subprocess.PIPE if sound else subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=log, bufsize=0, **NO_WINDOW)
        if sound:
            threading.Thread(target=feed_sound, args=(sound, proc), daemon=True).start()
        end = time.time() + 20
        while proc.poll() is None and time.time() < end:
            if (Path(folder) / "s3.ts").exists():      # three finished pieces to start from
                return proc, bool(sound)
            time.sleep(0.1)
        proc.kill()
        proc.wait()
    return None, False
