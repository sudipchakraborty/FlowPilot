"""! Read-only playback of in-memory audio and video attachments."""

from PySide6.QtCore import QBuffer, QIODevice, QSignalBlocker, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget


AUDIO = {".aac", ".aif", ".aiff", ".flac", ".m4a", ".mp3", ".oga", ".ogg", ".opus", ".wav", ".wma"}
VIDEO = {".3gp", ".avi", ".m4v", ".mkv", ".mov", ".mp4", ".mpeg", ".mpg", ".ogv", ".webm", ".wmv"}


def _media_header(data: bytes) -> bool:
    """! Accept binary containers before handing bytes to Qt. Exclude text playlists and streams."""
    return (
        data.startswith((b"ID3", b"fLaC", b"OggS", b"\x1aE\xdf\xa3", b"\x30\x26\xb2\x75",
                         b"\x00\x00\x01\xba", b"\x00\x00\x01\xb3"))
        or data[4:8] in (b"ftyp", b"moov", b"mdat", b"wide")
        or (data.startswith((b"RIFF", b"RF64", b"FORM")) and data[8:12] in (b"WAVE", b"AVI ", b"AIFF", b"AIFC"))
        or (len(data) > 2 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0)
    )


def _time(milliseconds):
    minutes, seconds = divmod(milliseconds // 1000, 60)
    return f"{minutes}:{seconds:02d}"


class MediaPreview(QWidget):
    """! Play a local byte snapshot on demand, with no file path, URL or automatic playback."""

    def __init__(self, suffix: str, content: bytes, parent=None):
        if not _media_header(content):
            raise ValueError("This is not a supported audio or video file.")
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.player = QMediaPlayer(self)
        if not self.player.isAvailable():
            raise ValueError("Media playback is unavailable on this device.")
        self.audio = QAudioOutput(self.player)
        self.player.setAudioOutput(self.audio)
        if suffix in VIDEO:
            from PySide6.QtMultimediaWidgets import QVideoWidget

            self.video = QVideoWidget()
            layout.addWidget(self.video, 1)
            self.player.setVideoOutput(self.video)
        self.status = QLabel("Loading media…")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        controls = QHBoxLayout()
        self.play = QPushButton("Play")
        self.play.setEnabled(False)
        self.play.clicked.connect(self._toggle)
        controls.addWidget(self.play)
        self.seek = QSlider(Qt.Orientation.Horizontal)
        self.seek.setAccessibleName("Playback position")
        self.seek.setRange(0, 10000)
        self.seek.setEnabled(False)
        self.seek.setTracking(False)
        self.seek.valueChanged.connect(self._seek)
        controls.addWidget(self.seek, 1)
        self.time = QLabel("0:00 / 0:00")
        controls.addWidget(self.time)
        mute = QPushButton("Mute")
        mute.setCheckable(True)
        mute.toggled.connect(self.audio.setMuted)
        controls.addWidget(mute)
        layout.addLayout(controls)
        self.player.errorOccurred.connect(self._failed)
        self.player.mediaStatusChanged.connect(self._status_changed)
        self.player.playbackStateChanged.connect(self._playback_changed)
        self.player.positionChanged.connect(self._sync)
        self.player.durationChanged.connect(self._sync)
        self.player.seekableChanged.connect(self._sync)
        self.source = QBuffer(self.player)
        self.source.setData(content)
        self.source.open(QIODevice.OpenModeFlag.ReadOnly)
        self.player.setSourceDevice(self.source)

    def _toggle(self):
        if self.player.isPlaying():
            self.player.pause()
        else:
            self.player.play()

    def _playback_changed(self):
        self.play.setText("Pause" if self.player.isPlaying() else "Play")

    def _failed(self):
        self.status.setText("Playback failed. Use Download to try this file in another media player.")
        self.status.show()
        self.play.setEnabled(False)
        self.seek.setEnabled(False)

    def _status_changed(self, status):
        if status == self.player.MediaStatus.InvalidMedia:
            self._failed()
        elif status == self.player.MediaStatus.LoadedMedia:
            self.status.hide()
            self.play.setEnabled(True)
            self._sync()

    def _seek(self, value):
        self.player.setPosition(value * self.player.duration() // self.seek.maximum())

    def _sync(self):
        duration, position = self.player.duration(), self.player.position()
        self.time.setText(f"{_time(position)} / {_time(duration)}")
        self.seek.setEnabled(self.play.isEnabled() and duration > 0 and self.player.isSeekable())
        if duration > 0 and not self.seek.isSliderDown():
            with QSignalBlocker(self.seek):
                self.seek.setValue(position * self.seek.maximum() // duration)
