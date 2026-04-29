from rest_framework import serializers


class RouteOptimizeRequestSerializer(serializers.Serializer):
    start_location = serializers.CharField(
        max_length=200,
        help_text='e.g. "Dallas, TX" or a US street address',
    )
    end_location = serializers.CharField(
        max_length=200,
        help_text='e.g. "Chicago, IL"',
    )

    def validate_start_location(self, value: str) -> str:
        v = value.strip()
        if not v:
            raise serializers.ValidationError("start_location cannot be empty.")
        return v

    def validate_end_location(self, value: str) -> str:
        v = value.strip()
        if not v:
            raise serializers.ValidationError("end_location cannot be empty.")
        return v
