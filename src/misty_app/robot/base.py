class Base:
    def __init__(self, client):
        self.client = client
        self.is_driving = False

    def drive(self, linear: float, angular: float):
        self.client.sdk.drive(linearVelocity=linear, angularVelocity=angular).raise_for_status()
        self.is_driving = True

    def stop(self, force=False):
        if force or self.is_driving:
            self.client.sdk.stop().raise_for_status()
        self.is_driving = False
