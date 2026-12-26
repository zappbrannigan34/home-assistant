# Power Recovery / Восстановление после отключения питания и старта HA

## Назначение

Пакет повышает отказоустойчивость умного дома после перебоев электропитания и холодного старта Home Assistant (`hass.zapbrannigan.org`):

1. **Отказоустойчивая группа штор комнаты Зап (`cover.curtain_zap_group`)** — нативная `cover: - platform: group` поверх `cover.curtain_zap_left` и `cover.curtain_zap_back`. Пока хотя бы одна штора в сети, группа остаётся доступной (`open`/`closed`) и управляет живой шторой без ошибки `DEVICE_UNREACHABLE` в Алисе.
2. **Автодогрузка застрявших интеграций (`automation.power_recovery_reload_integrations`)** — если после старта HA локальные Wi-Fi интеграции (`wled`, `shelly`, `ipp`) ушли в длинный `setup_retry`, автоматизация на контрольных точках `00:01:45`, `+00:02:15` (`04:00`) и `+00:05:00` (`09:00`) точечно вызывает `homeassistant.reload_config_entry` (с `continue_on_error: true`) **только** для тех сущностей, которые всё ещё в `unavailable`. Работающие устройства не затрагиваются.
3. **Однократный диагностический отчёт (`automation.power_recovery_post_boot_report`)** — через `00:04:15` после старта HA (после 2-й волны автодогрузки, прогрева Zigbee2MQTT, LocalTuya и сторожа WLED) проверяет ровно 28 активных штатных 220В/сетевых устройств квартиры. Если все на связи — ничего не отправляет (`0` шума); при наличии недоступных отправляет одно тихое сообщение через `script.notify_dispatch` (`level: p2_maintenance`, `tag: power_recovery_post_boot`).

## Создаваемые сущности

| Entity ID | Тип | Назначение |
|---|---|---|
| `cover.curtain_zap_group` | `cover` (`group`) | Отказоустойчивая группа штор в комнате Зап (`curtain_zap_left` + `curtain_zap_back`), проброшена в УДЯ как «Шторы» |
| `automation.power_recovery_reload_integrations` | `automation` | Поэтапная автодогрузка `wled` (`light.wled`, `light.wled_lobby`), `shelly` (`switch.rozetki`), `ipp` (`sensor.canon_bx110_series`) при `unavailable` после старта HA |
| `automation.power_recovery_post_boot_report` | `automation` | Однократный пост-загрузочный отчёт (`+4м15с`) в Telegram через `script.notify_dispatch` при недоступных штатных устройствах |

## Инварианты и ограничения

- Ни одна автоматизация пакета не переключает силовые реле, розетки, свет или приводы.
- В список пост-загрузочного отчёта **намеренно не включены** архивные/отключённые устройства (`rozetka1`, `smart_socket`, `drivent_masyanya`, `curtain_eva`, `xiaomi_c400`, ТВ, старые батарейные датчики) и принтер `Canon BX110`, чтобы исключить ложный спам при штатных перезагрузках.
- `entry_id` для `homeassistant.reload_config_entry` вычисляется динамически через `config_entry_id(...)` в момент проверки, без хардкода идентификаторов.
- В Умном доме Яндекса (комната **Зап**):
  - `cover.curtain_zap_group` → **`Шторы`** (`devices.types.openable`)
  - `cover.curtain_zap_left` → **`Штора слева`**
  - `cover.curtain_zap_back` → **`Штора сзади`**
  - `switch.switch_zap` → **`Лампочка`** + дополнительное голосовое имя **`Верхний свет`** (тип сохранён `devices.types.switch`, чтобы не конфликтовать с основным `light.wled` «Свет»).

## Установка

1. Скопировать `packages/power_recovery/power_recovery.yaml` в `/config/packages/power_recovery/power_recovery.yaml`.
2. Проверить конфигурацию (`POST /api/config/core/check_config` → `valid`).
3. Так как пакет добавляет новую сущность `cover.curtain_zap_group` (`cover: - platform: group`), при первом внедрении выполнить `homeassistant.restart` (если `group.reload` не создаёт новую группу `cover`), а для последующих правок логики автоматизаций достаточно `automation.reload`.

## Version

- **1.1.0** (2026-12-26) — добавлен светильник прихожей `light.wled_lobby` (`192.168.88.157`) в автодогрузку интеграций и пост-загрузочный отчёт (28 устройств).
- **1.0.0** (2026-12-08) — первичная версия: `cover.curtain_zap_group`, `power_recovery_reload_integrations` и `power_recovery_post_boot_report`.
