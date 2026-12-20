from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.tenant import ESTABLISHMENT_HEADER, HEADER, TenantAPIView

from . import services
from .models import Note


class NoteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Note
        fields = ["id", "number", "text", "created_at"]
        read_only_fields = ["id", "number", "created_at"]


@extend_schema(
    parameters=[
        OpenApiParameter(HEADER, str, OpenApiParameter.HEADER, required=True),
        OpenApiParameter(ESTABLISHMENT_HEADER, str, OpenApiParameter.HEADER, required=True),
    ]
)
class NoteListView(TenantAPIView):
    module = "demo"
    required = {"GET": "demo_note.view", "POST": "demo_note.create"}

    @extend_schema(responses=NoteSerializer(many=True))
    def get(self, request):
        notes = Note.objects.filter(establishment_id=self.establishment_id).order_by(
            "created_at", "id"
        )
        return Response(NoteSerializer(notes, many=True).data)

    @extend_schema(request=NoteSerializer, responses={201: NoteSerializer})
    def post(self, request):
        serializer = NoteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        note = services.add_note(self.establishment_id, serializer.validated_data["text"])
        return Response(NoteSerializer(note).data, status=201)
