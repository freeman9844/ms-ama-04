from runtime.bus import BusSender, Envelope


class FakeBus(BusSender):
    def __init__(self) -> None:
        self.sent: list[Envelope] = []
        self.fail_next = 0

    def send(self, envelope: Envelope) -> None:
        if self.fail_next > 0:
            self.fail_next -= 1
            raise RuntimeError("bus unavailable")
        # Service Bus 중복 감지와 같은 규칙: 이미 보낸 message_id는 무시한다.
        if any(sent.message_id == envelope.message_id for sent in self.sent):
            return
        self.sent.append(envelope)
