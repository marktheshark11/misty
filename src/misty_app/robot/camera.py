import base64
from .connection import best_effort, get_prop

class Camera:
    def __init__(self, client):
        self.client = client

    def take_jpeg(self, width=640, height=480):
        response = self.client.sdk.get_request("cameras/rgb", json={"base64": True, "fileName": "vision.jpg", "width": width, "height": height, "displayOnScreen": False, "overwriteExisting": True}, timeout=(3, 15))
        response.raise_for_status()
        data = response.json()
        result = get_prop(data, "result", default=data)
        encoded = get_prop(result, "base64", "image")
        if not encoded:
            raise RuntimeError(f"Could not find Base64 image in Misty's response: {data}")
        if encoded.startswith("data:") and "," in encoded:
            encoded = encoded.split(",", 1)[1]
        return base64.b64decode(encoded)

    def start_av_stream(self, port, width, height, fps, bitrate):
        self._check(self.client.sdk.enable_av_streaming_service(), "Enabling the AV streaming service")
        best_effort("stop stale stream", self.client.sdk.stop_av_streaming)
        try:
            self._check(self.client.sdk.start_av_streaming(url=f"rtspd:{port}", width=width, height=height, frameRate=fps, videoBitRate=bitrate), "Starting the AV stream")
        except Exception as error:
            print(f"Stream start at {fps} fps failed ({error}); retrying at 24 fps.")
            self._check(self.client.sdk.start_av_streaming(url=f"rtspd:{port}", width=width, height=height, frameRate=24, videoBitRate=bitrate), "Starting the AV stream")

    @staticmethod
    def _check(response, what):
        response.raise_for_status()
        try:
            status = response.json().get("status")
        except ValueError:
            return
        if status and str(status).lower() != "success":
            raise RuntimeError(f"{what} failed: {response.text}")

    def stop_av_stream(self):
        best_effort("stop AV streaming", lambda: self.client.sdk.stop_av_streaming().raise_for_status())
        best_effort("re-enable camera", lambda: self.client.sdk.enable_camera_service().raise_for_status())

    def start_face_detection(self):
        self.client.sdk.start_face_detection().raise_for_status()

    def stop_face_detection(self):
        self.client.sdk.stop_face_detection().raise_for_status()
