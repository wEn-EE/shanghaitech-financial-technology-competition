"""Integer token accounting. Time is monotonic milliseconds; one request costs one token."""


class Bucket:
    def __init__(self, capacity, rate, now_ms):
        if type(capacity) is not int or type(rate) is not int or min(capacity, rate) < 1:
            raise ValueError("positive integer capacity and rate required")
        self.limit = 1000 * capacity
        self.credit = self.limit
        self.rate = rate
        self.last = now_ms

    def take(self, now_ms):
        if now_ms < self.last:
            raise ValueError("clock moved backwards")
        gained = (now_ms - self.last) * self.rate
        self.credit = min(self.limit, self.credit + gained)
        self.last = now_ms
        if self.credit >= 1000:
            self.credit -= 1000
            return True, 0
        missing = 1000 - self.credit
        wait_ms = (missing + self.rate - 1) // self.rate
        return False, wait_ms


if __name__ == "__main__":
    bucket = Bucket(3, 2, 0)
    for t in (0, 0, 0, 0, 250, 500, 500, 1000):
        allowed, wait = bucket.take(t)
        print(t, allowed, bucket.credit, wait)
