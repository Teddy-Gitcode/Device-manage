"""
Django REST Framework API views for the devices app.
Implements Google SRE Four Golden Signals API.
"""
import socket
import threading
from datetime import datetime, timedelta

from django.contrib.auth import authenticate
from django.db.models import Avg, Count, OuterRef, Prefetch, Subquery, Sum
from django.utils import timezone
from rest_framework import viewsets, filters, status
from rest_framework.authtoken.models import Token
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from django.contrib.auth.models import User
from .models import Printer, PrinterLog, PrinterDailyStat, Consumable, UserProfile, PrintJob, AlertConfig
from .serializers import (
    PrinterSerializer,
    PrinterLogSerializer,
    PrinterDailyStatSerializer,
    ConsumableSerializer,
    PrintJobSerializer,
)
from .tasks import discover_printers, poll_all_active_printers, force_refresh_printer
from .permissions import IsViewer, IsOperator, IsAdminRole, user_role


def _send_test_page(ip: str, printer_name: str, port: int = 9100, timeout: int = 8):
    """
    Send a minimal PCL test page to a printer via raw TCP (JetDirect port 9100).
    Returns (success: bool, message: str).
    """
    now = datetime.now().strftime('%d %b %Y  %H:%M:%S')
    text = (
        "\n\n\n"
        "  ================================================\n"
        "  KETEPA PRINT FLEET MONITOR\n"
        "  ================================================\n"
        "\n"
        "  TEST PAGE\n"
        "\n"
        f"  Printer  : {printer_name}\n"
        f"  IP       : {ip}\n"
        f"  Printed  : {now}\n"
        "\n"
        "  If you can read this, the printer is\n"
        "  functioning correctly.\n"
        "\n\n\n\n"
    )
    # \x1bE = PCL reset, \x0C = form feed (page eject)
    payload = b"\x1bE" + text.encode("ascii", errors="replace") + b"\x0C\x1bE"
    try:
        with socket.create_connection((ip, port), timeout=timeout) as sock:
            sock.sendall(payload)
        return True, f"Test page sent to {printer_name} ({ip})"
    except OSError as e:
        return False, f"Could not reach {printer_name} ({ip}:{port}): {e}"


class PrinterViewSet(viewsets.ModelViewSet):
    """
    ViewSet for Printer CRUD operations.
    Returns only active printers by default.
    Supports search by ip_address and name, filtering by current_status.
    """

    permission_classes = [IsViewer]

    def get_permissions(self):
        if self.action in ('create', 'partial_update', 'update', 'discover', 'poll', 'refresh'):
            return [IsOperator()]
        if self.action == 'destroy':
            return [IsAdminRole()]
        return [IsViewer()]
    serializer_class = PrinterSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["ip_address", "name", "model_name", "location"]
    ordering_fields = [
        "name",
        "ip_address",
        "last_polled_at",
        "current_status",
        "device_health",
        "total_page_count",
    ]

    def get_queryset(self):
        """Return active printers by default; support query params for filtering."""
        today = timezone.now().date()
        queryset = Printer.objects.prefetch_related(
            Prefetch(
                "daily_stats",
                queryset=PrinterDailyStat.objects.filter(date=today),
                to_attr="today_stats_list",
            )
        )

        # Filter by active: default True, allow ?active=false to include inactive
        active_param = self.request.query_params.get("active")
        if active_param is None:
            queryset = queryset.filter(active=True)
        elif active_param.lower() in ("false", "0"):
            queryset = queryset.filter(active=False)
        elif active_param.lower() in ("true", "1"):
            queryset = queryset.filter(active=True)

        # Filter by current_status (e.g. ?current_status=3 for Idle)
        current_status = self.request.query_params.get("current_status")
        if current_status is not None:
            queryset = queryset.filter(current_status=current_status)

        # Filter by device_health (e.g. ?device_health=2 for Running)
        device_health = self.request.query_params.get("device_health")
        if device_health is not None:
            queryset = queryset.filter(device_health=device_health)

        return queryset.order_by("name")

    @action(detail=False, methods=["post"], url_path="discover")
    def discover(self, request):
        """Trigger network discovery to scan for printers."""
        task = discover_printers.delay()
        return Response(
            {"status": "started", "message": "Discovery in progress.", "task_id": str(task.id)},
            status=status.HTTP_202_ACCEPTED,
        )

    @action(detail=False, methods=["post"], url_path="poll")
    def poll(self, request):
        """Trigger immediate poll of all active printers."""
        task = poll_all_active_printers.delay()
        return Response(
            {"status": "started", "message": "Polling in progress.", "task_id": str(task.id)},
            status=status.HTTP_202_ACCEPTED,
        )

    @action(detail=True, methods=["post"], url_path="refresh")
    def refresh(self, request, pk=None):
        """Force an immediate supply/toner walk for a single printer, bypassing the 30-min cooldown."""
        printer = self.get_object()
        task = force_refresh_printer.delay(printer.id)
        return Response(
            {"status": "started", "message": f"Refreshing {printer.name}…", "task_id": str(task.id)},
            status=status.HTTP_202_ACCEPTED,
        )

    @action(detail=True, methods=["post"], url_path="test-page")
    def test_page(self, request, pk=None):
        """Send a PCL test page to a single printer via raw TCP port 9100."""
        printer = self.get_object()
        ok, msg = _send_test_page(printer.ip_address, printer.name)
        if ok:
            return Response({"status": "sent", "message": msg})
        return Response({"status": "error", "message": msg}, status=status.HTTP_502_BAD_GATEWAY)

    @action(detail=False, methods=["post"], url_path="test-page-all")
    def test_page_all(self, request):
        """Send a PCL test page to all active printers (non-blocking, threaded)."""
        printers = Printer.objects.filter(active=True).values_list("ip_address", "name")
        results = {}

        def _send(ip, name):
            ok, msg = _send_test_page(ip, name)
            results[ip] = {"ok": ok, "message": msg}

        threads = [threading.Thread(target=_send, args=(ip, name), daemon=True) for ip, name in printers]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=12)

        sent  = sum(1 for r in results.values() if r["ok"])
        total = len(results)
        return Response({
            "status":  "done",
            "sent":    sent,
            "failed":  total - sent,
            "total":   total,
            "results": results,
        })

    @action(detail=False, methods=["get"], url_path="sre-signals")
    def sre_signals(self, request):
        """
        Google SRE Four Golden Signals endpoint.
        GET /api/devices/printers/sre-signals/
        """
        active = Printer.objects.filter(active=True)
        total_active = active.count()
        if total_active == 0:
            return Response({
                "traffic": {"pages_per_hour": 0},
                "errors": {"current_error_rate": 0.0, "error_count": 0, "total_active": 0},
                "saturation": {"low_toner_count": 0},
                "latency": {"network_latency_avg": 0},
            })

        # Traffic: pages_per_hour - today's print volume / hours elapsed
        today = timezone.now().date()
        today_stats = PrinterDailyStat.objects.filter(date=today).aggregate(
            total=Sum("total_pages_printed")
        )
        pages_today = int(today_stats["total"] or 0)
        hours_elapsed = max(1, (timezone.now() - timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)).total_seconds() / 3600)
        pages_per_hour = int(pages_today / hours_elapsed)

        # Errors: % of printers in device_health 3 (Warning) or 5 (Down)
        error_count = active.filter(device_health__in=(3, 5)).count()
        current_error_rate = round((error_count / total_active) * 100, 2)

        # Saturation: printers with toner/supply < 10%
        low_toner_count = active.filter(
            min_supply_percent__isnull=False,
            min_supply_percent__lt=10,
        ).count()

        # Latency: average last_latency_ms across active printers
        latency_agg = active.filter(last_latency_ms__isnull=False).aggregate(
            avg=Avg("last_latency_ms")
        )
        network_latency_avg = int(latency_agg["avg"] or 0)

        return Response({
            "traffic": {"pages_per_hour": pages_per_hour},
            "errors": {
                "current_error_rate": current_error_rate,
                "error_count": error_count,
                "total_active": total_active,
            },
            "saturation": {"low_toner_count": low_toner_count},
            "latency": {"network_latency_avg": network_latency_avg},
        })


class PrinterLogViewSet(viewsets.ReadOnlyModelViewSet):
    """Read-only ViewSet for PrinterLog (historical data)."""

    permission_classes = [IsViewer]
    serializer_class = PrinterLogSerializer
    filter_backends = [filters.OrderingFilter]

    def get_queryset(self):
        queryset = PrinterLog.objects.select_related("printer").order_by("-timestamp")
        printer_id = self.request.query_params.get("printer")
        if printer_id is not None:
            queryset = queryset.filter(printer_id=printer_id)
        event_type = self.request.query_params.get("event_type")
        if event_type is not None:
            queryset = queryset.filter(event_type=event_type)
        return queryset


class PrinterDailyStatViewSet(viewsets.ReadOnlyModelViewSet):
    """Read-only ViewSet for PrinterDailyStat (dashboard charts)."""

    permission_classes = [IsViewer]
    serializer_class = PrinterDailyStatSerializer
    filter_backends = [filters.OrderingFilter]

    def get_queryset(self):
        queryset = PrinterDailyStat.objects.select_related("printer").order_by("-date")
        printer_id = self.request.query_params.get("printer")
        if printer_id is not None:
            queryset = queryset.filter(printer_id=printer_id)
        date_val = self.request.query_params.get("date")
        if date_val is not None:
            queryset = queryset.filter(date=date_val)
        return queryset


class ConsumableViewSet(viewsets.ModelViewSet):
    """
    ViewSet for Consumable CRUD operations with analytics and predictions.
    Supports filtering by printer, category, and status.
    Supports ordering by level_percent and estimated_days_remaining.
    """

    permission_classes = [IsViewer]

    def get_permissions(self):
        if self.action in ('create', 'partial_update', 'update', 'destroy'):
            return [IsOperator()]
        return [IsViewer()]
    serializer_class = ConsumableSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["name", "part_number", "serial_number", "supplier"]
    ordering_fields = [
        "level_percent",
        "estimated_days_remaining",
        "status",
        "updated_at",
        "pages_printed_with_this",
    ]

    def get_queryset(self):
        """Return consumables with optional filtering."""
        queryset = Consumable.objects.select_related("printer").order_by("-updated_at")

        # Filter by printer ID
        printer_id = self.request.query_params.get("printer")
        if printer_id is not None:
            queryset = queryset.filter(printer_id=printer_id)

        # Filter by category
        category = self.request.query_params.get("category")
        if category is not None:
            queryset = queryset.filter(category=category)

        # Filter by status
        status_param = self.request.query_params.get("status")
        if status_param is not None:
            queryset = queryset.filter(status=status_param)

        # Filter by color
        color = self.request.query_params.get("color")
        if color is not None:
            queryset = queryset.filter(color__iexact=color)

        # Filter by type
        type_param = self.request.query_params.get("type")
        if type_param is not None:
            queryset = queryset.filter(type=type_param)

        # Filter low consumables
        is_low = self.request.query_params.get("is_low")
        if is_low is not None and is_low.lower() in ("true", "1"):
            queryset = queryset.filter(is_low=True)

        # Filter empty consumables
        is_empty = self.request.query_params.get("is_empty")
        if is_empty is not None and is_empty.lower() in ("true", "1"):
            queryset = queryset.filter(is_empty=True)

        return queryset


@api_view(['POST'])
@permission_classes([AllowAny])
def login_view(request):
    """Token-based login endpoint. POST {username, password} -> {token, username, email}"""
    username = request.data.get('username')
    password = request.data.get('password')
    if not username or not password:
        return Response({'error': 'Username and password required.'}, status=status.HTTP_400_BAD_REQUEST)
    user = authenticate(username=username, password=password)
    if user is not None:
        token, _ = Token.objects.get_or_create(user=user)
        return Response({
            'token':      token.key,
            'username':   user.username,
            'email':      user.email or '',
            'first_name': user.first_name,
            'last_name':  user.last_name,
            'role':       user_role(user),
        })
    return Response({'error': 'Invalid credentials.'}, status=status.HTTP_401_UNAUTHORIZED)


@api_view(['POST'])
@permission_classes([AllowAny])
def register_view(request):
    """Self-registration: creates a Viewer-role account and returns a token."""
    username   = request.data.get('username', '').strip()
    password   = request.data.get('password', '')
    email      = request.data.get('email', '').strip()
    first_name = request.data.get('first_name', '').strip()
    last_name  = request.data.get('last_name', '').strip()

    if not username or not password:
        return Response({'error': 'Username and password are required.'}, status=status.HTTP_400_BAD_REQUEST)
    if len(password) < 8:
        return Response({'error': 'Password must be at least 8 characters.'}, status=status.HTTP_400_BAD_REQUEST)
    if User.objects.filter(username=username).exists():
        return Response({'error': 'Username is already taken.'}, status=status.HTTP_400_BAD_REQUEST)
    if email and User.objects.filter(email=email).exists():
        return Response({'error': 'Email address is already in use.'}, status=status.HTTP_400_BAD_REQUEST)

    user = User.objects.create_user(
        username=username, password=password, email=email,
        first_name=first_name, last_name=last_name,
    )
    profile, _ = UserProfile.objects.get_or_create(user=user)
    profile.role = UserProfile.VIEWER
    profile.save()

    token, _ = Token.objects.get_or_create(user=user)
    return Response({
        'token':      token.key,
        'username':   user.username,
        'email':      user.email or '',
        'first_name': user.first_name,
        'last_name':  user.last_name,
        'role':       UserProfile.VIEWER,
    }, status=status.HTTP_201_CREATED)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def logout_view(request):
    """Invalidate the user's auth token."""
    try:
        request.user.auth_token.delete()
    except Exception:
        pass
    return Response({'message': 'Logged out successfully.'})


@api_view(['GET', 'PATCH'])
@permission_classes([IsAuthenticated])
def me_view(request):
    """GET/PATCH the current user's profile."""
    user = request.user
    if request.method == 'GET':
        return Response({
            'username': user.username,
            'email': user.email,
            'first_name': user.first_name,
            'last_name': user.last_name,
            'date_joined': user.date_joined,
            'last_login': user.last_login,
            'role': user_role(user),
        })
    # PATCH
    allowed = ('email', 'first_name', 'last_name')
    for field in allowed:
        if field in request.data:
            setattr(user, field, request.data[field])
    user.save(update_fields=[f for f in allowed if f in request.data])
    return Response({
        'username': user.username,
        'email': user.email,
        'first_name': user.first_name,
        'last_name': user.last_name,
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def change_password_view(request):
    """POST {current_password, new_password} to change password."""
    current = request.data.get('current_password', '')
    new_pw = request.data.get('new_password', '')
    if not current or not new_pw:
        return Response({'error': 'current_password and new_password required.'}, status=status.HTTP_400_BAD_REQUEST)
    if len(new_pw) < 8:
        return Response({'error': 'New password must be at least 8 characters.'}, status=status.HTTP_400_BAD_REQUEST)
    user = authenticate(username=request.user.username, password=current)
    if user is None:
        return Response({'error': 'Current password is incorrect.'}, status=status.HTTP_400_BAD_REQUEST)
    user.set_password(new_pw)
    user.save()
    # Re-issue token so the session stays alive
    Token.objects.filter(user=user).delete()
    token = Token.objects.create(user=user)
    return Response({'message': 'Password changed.', 'token': token.key})


# ============================================================================
# User Management (admin only)
# ============================================================================

@api_view(['GET'])
@permission_classes([IsAdminRole])
def users_list_view(request):
    """GET /api/auth/users/ — list all users with roles."""
    users = User.objects.select_related('profile').order_by('username')
    data = []
    for u in users:
        data.append({
            'id': u.id,
            'username': u.username,
            'email': u.email,
            'first_name': u.first_name,
            'last_name': u.last_name,
            'role': user_role(u),
            'is_active': u.is_active,
            'date_joined': u.date_joined,
            'last_login': u.last_login,
        })
    return Response(data)


@api_view(['POST'])
@permission_classes([IsAdminRole])
def user_create_view(request):
    """POST /api/auth/users/ — create a new user with a role."""
    username = request.data.get('username', '').strip()
    password = request.data.get('password', '')
    email    = request.data.get('email', '').strip()
    role     = request.data.get('role', UserProfile.VIEWER)

    if not username or not password:
        return Response({'error': 'username and password are required.'}, status=status.HTTP_400_BAD_REQUEST)
    if len(password) < 8:
        return Response({'error': 'Password must be at least 8 characters.'}, status=status.HTTP_400_BAD_REQUEST)
    if role not in (UserProfile.VIEWER, UserProfile.OPERATOR, UserProfile.ADMIN):
        return Response({'error': 'Invalid role.'}, status=status.HTTP_400_BAD_REQUEST)
    if User.objects.filter(username=username).exists():
        return Response({'error': 'Username already exists.'}, status=status.HTTP_400_BAD_REQUEST)

    user = User.objects.create_user(username=username, password=password, email=email)
    profile, _ = UserProfile.objects.get_or_create(user=user)
    profile.role = role
    profile.save()

    return Response({
        'id': user.id,
        'username': user.username,
        'email': user.email,
        'role': role,
    }, status=status.HTTP_201_CREATED)


@api_view(['PATCH', 'DELETE'])
@permission_classes([IsAdminRole])
def user_detail_view(request, user_id):
    """PATCH/DELETE /api/auth/users/<id>/"""
    try:
        target = User.objects.select_related('profile').get(pk=user_id)
    except User.DoesNotExist:
        return Response({'error': 'User not found.'}, status=status.HTTP_404_NOT_FOUND)

    # Prevent self-demotion/deletion
    if target == request.user and request.method == 'DELETE':
        return Response({'error': 'Cannot delete your own account.'}, status=status.HTTP_400_BAD_REQUEST)

    if request.method == 'DELETE':
        target.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    # PATCH — update role and/or active status
    role = request.data.get('role')
    is_active = request.data.get('is_active')

    if role is not None:
        if role not in (UserProfile.VIEWER, UserProfile.OPERATOR, UserProfile.ADMIN):
            return Response({'error': 'Invalid role.'}, status=status.HTTP_400_BAD_REQUEST)
        if target == request.user and role != UserProfile.ADMIN:
            return Response({'error': 'Cannot demote your own account.'}, status=status.HTTP_400_BAD_REQUEST)
        profile, _ = UserProfile.objects.get_or_create(user=target)
        profile.role = role
        profile.save()

    if is_active is not None:
        target.is_active = bool(is_active)
        target.save(update_fields=['is_active'])

    return Response({
        'id': target.id,
        'username': target.username,
        'role': user_role(target),
        'is_active': target.is_active,
    })


class PrintJobViewSet(viewsets.ModelViewSet):
    """
    Print job tracking.
    POST /api/devices/print-jobs/          → Windows agent submits new job
    GET  /api/devices/print-jobs/          → paginated job list (frontend)
    GET  /api/devices/print-jobs/user-stats/ → per-user aggregates for last 30 days
    """
    queryset           = PrintJob.objects.select_related('printer').order_by('-printed_at')
    serializer_class   = PrintJobSerializer
    permission_classes = [IsAuthenticated]
    filter_backends    = [filters.OrderingFilter]
    ordering_fields    = ['printed_at', 'pages', 'username']

    def get_permissions(self):
        if self.request.method in ('POST',):
            return [IsAuthenticated()]
        return [IsViewer()]

    @action(detail=False, methods=['get'], url_path='user-stats')
    def user_stats(self, request):
        """Per-user page totals, job count, estimated cost and most-used printer — last 30 days."""
        cutoff = timezone.now() - timedelta(days=30)

        top_printer_sq = (
            PrintJob.objects
            .filter(printed_at__gte=cutoff, username=OuterRef('username'))
            .values('printer_name')
            .annotate(c=Count('id'))
            .order_by('-c')
            .values('printer_name')[:1]
        )

        qs = (
            PrintJob.objects
            .filter(printed_at__gte=cutoff)
            .values('username')
            .annotate(
                pages=Sum('pages'),
                job_count=Count('id'),
                top_printer=Subquery(top_printer_sq),
            )
            .order_by('-pages')[:20]
        )

        COST_PER_PAGE = 0.30  # KES
        PALETTE = ['#0f6cbd', '#107c10', '#835c00', '#a4262c', '#5c2d91', '#038387']
        results = []
        for row in qs:
            raw  = row['username']
            name = raw.split('\\')[-1] if '\\' in raw else raw
            parts    = name.replace('.', ' ').split()
            initials = ''.join(p[0].upper() for p in parts[:2]) or name[:2].upper()
            color    = PALETTE[abs(hash(raw)) % len(PALETTE)]
            results.append({
                'username':     raw,
                'display_name': name,
                'initials':     initials,
                'color':        color,
                'pages':        row['pages'] or 0,
                'job_count':    row['job_count'],
                'cost':         round((row['pages'] or 0) * COST_PER_PAGE),
                'top_printer':  row['top_printer'] or '',
                'last_seen':    None,
            })
        return Response(results)


class AlertConfigView(APIView):
    """GET/PATCH the singleton alert configuration (recipients + threshold)."""
    permission_classes = [IsAuthenticated]

    def _serialize(self, config):
        return {
            'recipients':          config.recipients,
            'low_toner_threshold': config.low_toner_threshold,
            'from_email':          config.from_email,
            'smtp_user':           config.smtp_user,
            'smtp_password_set':   bool(config.smtp_password),  # never return the real password
        }

    def get(self, request):
        return Response(self._serialize(AlertConfig.get()))

    def patch(self, request):
        config = AlertConfig.get()
        if 'recipients' in request.data:
            config.recipients = request.data['recipients'].strip()
        if 'low_toner_threshold' in request.data:
            try:
                config.low_toner_threshold = int(request.data['low_toner_threshold'])
            except (ValueError, TypeError):
                return Response({'error': 'low_toner_threshold must be an integer'}, status=400)
        if 'from_email' in request.data:
            config.from_email = request.data['from_email'].strip()
        if 'smtp_user' in request.data:
            config.smtp_user = request.data['smtp_user'].strip()
        if 'smtp_password' in request.data and request.data['smtp_password']:
            config.smtp_password = request.data['smtp_password']
        config.save()
        return Response(self._serialize(config))
