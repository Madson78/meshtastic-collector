"""Декларативная таблица маршрутов HTTP API.

Маршруты сгруппированы по доменам (система, узлы, сообщения, конфигурация,
ACK, пакеты, бот, обновления). Каждый маршрут ссылается на имя метода
`ApiHandler`. Порядок внутри группы важен для prefix-маршрутов: более
специфичный (`/api/packets/ports`) должен идти раньше общего (`/api/packets`).
"""

from dataclasses import dataclass
from typing import List, Optional


@dataclass(frozen=True)
class Route:
    """Один маршрут: путь, метод-обработчик и способ сопоставления."""

    path: str
    handler: str
    mode: str = 'exact'   # exact | prefix | exact_or_query
    arg: Optional[str] = None  # 'last_segment' — передать последний сегмент пути

    def matches(self, value: str) -> bool:
        if self.mode == 'prefix':
            return value.startswith(self.path)
        if self.mode == 'exact_or_query':
            return value == self.path or value.startswith(self.path + '?')
        return value == self.path


# ==================== GET ====================

SYSTEM_GET: List[Route] = [
    Route('/health', '_handle_health'),
    Route('/ping', '_handle_ping'),
    Route('/api/debug_status', '_handle_debug_status'),
    Route('/api/display/state', '_handle_display_state'),
]

NODES_GET: List[Route] = [
    Route('/nodes', '_handle_nodes'),
    Route('/me', '_handle_me'),
    Route('/api/certificates', '_handle_certificates'),
    Route('/api/network_stats', '_handle_network_stats', mode='prefix'),
    Route('/api/local_stats', '_handle_local_stats', mode='prefix'),
    Route('/api/nodes_with_changes', '_handle_nodes_with_changes'),
    Route('/api/node_name_changes', '_handle_node_name_changes'),
    Route('/api/validate_name', '_handle_validate_name'),
    Route('/api/device_removal/status', '_handle_device_removal_status', mode='prefix'),
]

MESSAGES_GET: List[Route] = [
    Route('/api/messages/channel', '_handle_channel_messages', mode='prefix'),
    Route('/api/messages/broadcast', '_handle_broadcast_messages', mode='prefix'),
    Route('/api/messages/private', '_handle_private_messages', mode='prefix'),
    Route('/traceroutes', '_handle_traceroutes', mode='exact_or_query'),
    Route('/api/unread', '_handle_unread'),
    Route('/api/last_private_time', '_handle_last_private_time'),
    Route('/api/data', '_handle_data_stats'),
    Route('/api/debug_unread', '_handle_debug_unread'),
    Route('/api/message_status', '_handle_message_status'),
    Route('/api/telemetry_history', '_handle_telemetry_history', mode='prefix'),
    Route('/api/chat_notifications', '_handle_chat_notifications_get'),
]

CONFIG_GET: List[Route] = [
    Route('/myconfig', '_handle_myconfig'),
    Route('/lora_config', '_handle_lora_config'),
    Route('/device_config', '_handle_device_config'),
    Route('/channels', '_handle_channels'),
    Route('/channels/refresh', '_handle_channels_refresh'),
    Route('/api/bot/config', '_handle_bot_config'),
]

ACK_GET: List[Route] = [
    Route('/api/ack/stats', '_handle_ack_stats'),
    Route('/api/ack/pending', '_handle_ack_pending'),
]

PACKETS_GET: List[Route] = [
    Route('/api/packets/ports', '_handle_packet_ports', mode='prefix'),
    Route('/api/packets', '_handle_packets_get', mode='prefix'),
]

UPDATER_GET: List[Route] = [
    Route('/api/updater', '_handle_updater_status', mode='prefix'),
]

FIRMWARE_GET: List[Route] = [
    Route('/api/firmware/ota/status', '_handle_firmware_ota_status', mode='exact_or_query'),
    Route('/api/firmware/backups', '_handle_firmware_backups', mode='exact_or_query'),
    Route('/api/firmware', '_handle_firmware_list', mode='exact_or_query'),
]

DISCOVERY_GET: List[Route] = [
    Route('/api/discovery/presets', '_handle_discovery_presets'),
    Route('/api/discovery/status', '_handle_discovery_status'),
    Route('/api/discovery/results', '_handle_discovery_results', mode='exact_or_query'),
    Route('/api/discovery/history', '_handle_discovery_history', mode='exact_or_query'),
    Route('/api/discovery/beacons', '_handle_discovery_beacons', mode='exact_or_query'),
]

GET_ROUTES: List[Route] = (
    SYSTEM_GET + NODES_GET + MESSAGES_GET + CONFIG_GET
    + ACK_GET + PACKETS_GET + UPDATER_GET + FIRMWARE_GET + DISCOVERY_GET
)


# ==================== POST ====================

MESSAGES_POST: List[Route] = [
    Route('/send', '_handle_send'),
    Route('/traceroute', '_handle_traceroute_send'),
    Route('/api/mark_read', '_handle_mark_read'),
    Route('/api/clear_chat_by_dest', '_handle_clear_chat_by_dest'),
    Route('/api/clear_chat', '_handle_clear_chat'),
    Route('/api/clear_traceroutes', '_handle_clear_traceroutes'),
]

NODES_POST: List[Route] = [
    Route('/api/nodes/delete', '_handle_nodes_delete'),
    Route('/api/nodes/remove_from_device', '_handle_remove_from_device'),
    Route('/api/nodes/refresh', '_handle_node_refresh'),
    Route('/api/nodes/neighbor_info', '_handle_node_neighbor_info'),
    Route('/api/nodes/shared_contact', '_handle_node_shared_contact'),
    Route('/api/nodes/flag', '_handle_node_flag'),
]

DISPLAY_POST: List[Route] = [
    Route('/api/display/request', '_handle_display_request'),
    Route('/api/display/mirror', '_handle_display_mirror'),
    Route('/api/display/input', '_handle_display_input'),
]

CONFIG_POST: List[Route] = [
    Route('/lora_config', '_handle_lora_config_save'),
    Route('/device_config', '_handle_device_config_save'),
    Route('/api/device/reboot', '_handle_device_reboot'),
]

BOT_POST: List[Route] = [
    Route('/api/bot/toggle', '_handle_bot_toggle'),
    Route('/api/bot/rule/toggle', '_handle_bot_rule_toggle'),
    Route('/api/bot/rule/target', '_handle_bot_rule_target_toggle'),
    Route('/api/bot/broadcast/toggle', '_handle_bot_broadcast_toggle'),
    Route('/api/bot/channels/toggle', '_handle_bot_channels_toggle'),
    Route('/api/bot/private/toggle', '_handle_bot_private_toggle'),
    Route('/api/bot/reset', '_handle_bot_reset'),
]

ACK_POST: List[Route] = [
    Route('/api/ack/configure', '_handle_ack_configure'),
]

CHAT_POST: List[Route] = [
    Route('/api/chat_notifications', '_handle_chat_notifications_post'),
]

UPDATER_POST: List[Route] = [
    Route('/api/updater/', '_handle_updater_action', mode='prefix', arg='last_segment'),
]

FIRMWARE_POST: List[Route] = [
    Route('/api/firmware/upload', '_handle_firmware_upload', mode='prefix'),
    Route('/api/firmware/backup/delete', '_handle_firmware_backup_delete'),
    Route('/api/firmware/backup', '_handle_firmware_backup'),
    Route('/api/firmware/delete', '_handle_firmware_delete'),
    Route('/api/firmware/ota', '_handle_firmware_ota'),
]

DISCOVERY_POST: List[Route] = [
    Route('/api/discovery/start', '_handle_discovery_start'),
    Route('/api/discovery/stop', '_handle_discovery_stop'),
    Route('/api/discovery/next', '_handle_discovery_next'),
    Route('/api/discovery/beacons/clear', '_handle_discovery_beacons_clear'),
]

POST_ROUTES: List[Route] = (
    MESSAGES_POST + NODES_POST + BOT_POST + ACK_POST + CHAT_POST
    + UPDATER_POST + FIRMWARE_POST + DISPLAY_POST + CONFIG_POST + DISCOVERY_POST
)
