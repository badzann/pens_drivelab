class Timeline:
    """Unwrap clocks within a boot. Reject discontinuities incompatible with 50 Hz."""

    def __init__(self):
        self.previous = None
        self.session = self.elapsed = self.lost = 0

    def add(self, seq, stamp, epoch=None):
        reset = False
        if self.previous:
            last, time, boot = self.previous
            frames = (seq - last) % 65536
            delta = (stamp - time) % 2**32
            reset = (
                epoch != boot
                or not frames
                or delta == 0
                or delta > 0x7FFFFFFF
                or frames > 32768
            )
            if reset:
                self.session += 1
                self.elapsed = 0
            else:
                self.elapsed += delta
                self.lost += frames - 1
        self.previous = seq, stamp, epoch
        return reset
