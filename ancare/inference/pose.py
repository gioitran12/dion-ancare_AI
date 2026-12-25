import cv2
import torch
from torchvision.models.detection import KeypointRCNN_ResNet50_FPN_Weights, keypointrcnn_resnet50_fpn

from .fall import Pose

MODEL_VERSION = "keypointrcnn-coco-v1+rotate-fall-v1"


class PoseEstimator:
    version = MODEL_VERSION

    def predict_many(self, frame, previous):
        pose = self.predict(frame)
        return [pose] if pose is not None else []

    def __init__(self):
        weights = KeypointRCNN_ResNet50_FPN_Weights.COCO_V1
        self.model = keypointrcnn_resnet50_fpn(weights=weights, min_size=480, max_size=800).eval()

    @torch.inference_mode()
    def _estimate(self, frame):
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        tensor = torch.from_numpy(rgb).permute(2, 0, 1).float().div_(255)
        result = self.model([tensor])[0]
        selected = (result["scores"] >= 0.8).nonzero().flatten()
        if len(selected) != 1:
            return None, len(selected)
        i = selected.item()
        joints = [5, 6, 11, 12]
        if result["keypoints_scores"][i, joints].min().item() < 1:
            return None, 1
        points = result["keypoints"][i, joints, :2]
        x1, y1, x2, y2 = result["boxes"][i].tolist()
        return Pose(tuple(points[:2].mean(0).tolist()), tuple(points[2:].mean(0).tolist()),
                    y2-y1, x2-x1, (x1,y1,x2,y2)), 1

    def predict(self, frame):
        pose, count = self._estimate(frame)
        if pose is not None or count > 1:
            return pose

        # A horizontal body can be hard to detect with a model trained on upright people.
        height, width = frame.shape[:2]
        for rotation in (cv2.ROTATE_90_COUNTERCLOCKWISE, cv2.ROTATE_90_CLOCKWISE):
            rotated, count = self._estimate(cv2.rotate(frame, rotation))
            if count > 1:
                return None
            if rotated is None:
                continue

            def to_original(point):
                x, y = point
                if rotation == cv2.ROTATE_90_COUNTERCLOCKWISE:
                    return width - 1 - y, x
                return y, height - 1 - x

            x1, y1, x2, y2 = rotated.box
            ax, ay = to_original((x1, y1))
            bx, by = to_original((x2, y2))
            box = (min(ax,bx), min(ay,by), max(ax,bx), max(ay,by))
            return Pose(to_original(rotated.shoulder), to_original(rotated.hip),
                        rotated.width, rotated.height, box)
        return None
