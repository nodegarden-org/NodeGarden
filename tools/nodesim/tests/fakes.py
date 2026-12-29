class PublishResult:
    rc = 0


class FakeMQTT:
    def __init__(self):
        self.on_connect = None
        self.on_disconnect = None
        self.on_message = None
        self.published = []
        self.subscriptions = []
        self.connections = []
        self.disconnects = 0
        self.loop_starts = 0
        self.loop_stops = 0

    def username_pw_set(self, username, password):
        self.credentials = (username, password)

    def connect(self, host, port, keepalive):
        self.connection = (host, port, keepalive)
        self.connections.append(self.connection)
        if self.on_connect:
            self.on_connect(self, None, {}, 0)

    def disconnect(self):
        self.disconnects += 1
        if self.on_disconnect:
            self.on_disconnect(self, None, 0)

    def loop_start(self):
        self.loop_starts += 1

    def loop_stop(self):
        self.loop_stops += 1

    def publish(self, topic, payload, qos=0, retain=False):
        self.published.append((topic, payload, qos, retain))
        return PublishResult()

    def subscribe(self, topic, qos=0):
        self.subscriptions.append((topic, qos))

    def unsubscribe(self, topic):
        self.subscriptions = [item for item in self.subscriptions if item[0] != topic]

    def deliver(self, topic, payload):
        class Message:
            pass
        message = Message()
        message.topic = topic
        message.payload = payload
        self.on_message(self, None, message)
