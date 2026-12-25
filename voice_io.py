"""Push-to-talk speech recognition (Apple Speech) and spoken replies (`say`).

Native frameworks keep memory use low and work on Monterey Intel. Nothing listens until
the microphone button is pressed. Recording stops by itself after a short silence.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time

IS_MAC = sys.platform == "darwin"


class VoiceActivity:
    """Decide when an utterance is over from a series of dBFS levels."""

    def __init__(self, threshold: float = -35.0, silence: float = 1.5, maximum: float = 30.0, no_speech: float = 8.0):
        self.threshold, self.silence, self.maximum, self.no_speech = threshold, silence, maximum, no_speech
        self.started = self.last_voice = None

    def feed(self, level: float, now: float) -> bool:
        if self.started is None:
            self.started = now
        if level > self.threshold:
            self.last_voice = now
        if now - self.started >= self.maximum:
            return True
        if self.last_voice is None:
            return now - self.started >= self.no_speech
        return now - self.last_voice >= self.silence


class Speaker:
    def __init__(self):
        self.proc: subprocess.Popen | None = None

    def speak(self, text: str) -> None:
        self.stop()
        if IS_MAC and text.strip():
            self.proc = subprocess.Popen(["/usr/bin/say", "--", text[:1200]])

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        self.proc = None


class Listener:
    def __init__(self):
        self.recorder = None
        self.vad = None
        self.path = os.path.join(tempfile.gettempdir(), "freefall-utterance.wav")
        self.task = self.recognizer = None

    @property
    def recording(self) -> bool:
        return self.recorder is not None

    def start(self) -> None:
        if not IS_MAC:
            raise RuntimeError("Voice input is only available on macOS.")
        import AVFoundation
        import Foundation
        settings = {"AVFormatIDKey": 1819304813, "AVSampleRateKey": 16000.0, "AVNumberOfChannelsKey": 1,
                    "AVLinearPCMBitDepthKey": 16}
        url = Foundation.NSURL.fileURLWithPath_(self.path)
        recorder, error = AVFoundation.AVAudioRecorder.alloc().initWithURL_settings_error_(url, settings, None)
        if recorder is None:
            raise RuntimeError(f"Could not open the microphone: {error}")
        recorder.setMeteringEnabled_(True)
        if not recorder.record():
            raise RuntimeError("Recording did not start. Check the Microphone permission.")
        self.recorder, self.vad = recorder, VoiceActivity()

    def poll(self) -> bool:
        """Call about ten times a second; True means the speaker has finished."""
        if not self.recorder:
            return False
        self.recorder.updateMeters()
        return self.vad.feed(self.recorder.averagePowerForChannel_(0), time.monotonic())

    def cancel(self) -> None:
        if self.recorder:
            self.recorder.stop()
            self.recorder = None
        if self.task:
            self.task.cancel()
            self.task = None
        self._cleanup()

    def _cleanup(self) -> None:
        try:
            os.unlink(self.path)
        except OSError:
            pass

    def finish(self, on_done, on_device_only: bool = False) -> None:
        """Stop recording and transcribe. on_done(text, error) may arrive on any thread."""
        if not self.recorder:
            return
        heard = self.vad.last_voice is not None
        self.recorder.stop()
        self.recorder = None
        if not heard:
            self._cleanup()
            on_done("", "I did not hear anything.")
            return
        import Foundation
        import Speech
        recognizer = Speech.SFSpeechRecognizer.alloc().init()
        if recognizer is None or not recognizer.isAvailable():
            on_done("", "Speech recognition is unavailable for your language or you are offline.")
            return
        request = Speech.SFSpeechURLRecognitionRequest.alloc().initWithURL_(Foundation.NSURL.fileURLWithPath_(self.path))
        request.setShouldReportPartialResults_(False)
        if recognizer.supportsOnDeviceRecognition():
            request.setRequiresOnDeviceRecognition_(True)
        elif on_device_only:
            on_done("", "This Mac cannot transcribe on-device. Turn off 'On-device speech only' to use Apple's servers.")
            return

        def handler(result, error):
            if error is not None:
                self._cleanup()
                on_done("", str(error.localizedDescription()))
            elif result is not None and result.isFinal():
                self._cleanup()
                on_done(str(result.bestTranscription().formattedString()), "")

        self.recognizer = recognizer
        self.task = recognizer.recognitionTaskWithRequest_resultHandler_(request, handler)
