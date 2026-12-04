from enum import StrEnum

class Expression(StrEnum):
    IDLE = "e_defaultcontent.jpg"
    JOY = "e_joy.jpg"
    LOVE = "e_love.jpg"
    CAMERA = "e_SystemCamera.jpg"

class Eyes:
    def __init__(self, client):
        self.client = client
        self._current = None

    def set_expression(self, expr: Expression | str, force=False):
        if force or self._current != expr:
            self.client.sdk.display_image(fileName=str(expr)).raise_for_status()
            self._current = expr

    def set_led(self, r, g, b):
        self.client.sdk.change_led(red=r, green=g, blue=b).raise_for_status()

    def set_blinking(self, on: bool):
        self.client.sdk.set_blinking(blink=on).raise_for_status()
