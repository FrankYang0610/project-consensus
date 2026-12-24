import logging

from botocore.exceptions import BotoCoreError, ClientError
from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from core.serializers import ImageUploadSerializer
from core.utils import upload_image_to_r2

logger = logging.getLogger(__name__)


class ImageUploadRateThrottle(UserRateThrottle):
    scope = "image_upload"


class ImageUploadView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]
    throttle_classes = [ImageUploadRateThrottle]

    def post(self, request):
        # CKEditor sends "upload" and specifies its folder in the query string.
        serializer = ImageUploadSerializer(data={
            "image": request.data.get("image", request.data.get("upload")),
            "folder": request.data.get("folder", request.query_params.get("folder")),
        })
        if not serializer.is_valid():
            return Response(
                {"error": "Invalid upload request", "detail": serializer.errors},
                status=status.HTTP_400_BAD_REQUEST,
            )
        data = serializer.validated_data
        try:
            url = upload_image_to_r2(data["image"], folder=data["folder"], user=request.user)
        except (BotoCoreError, ClientError, OSError) as exc:
            logger.error("Image storage failed (%s)", type(exc).__name__)
            return Response({"error": "Image storage unavailable."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response({"url": url})
