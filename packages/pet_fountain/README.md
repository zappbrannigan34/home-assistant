# Pet Fountain / Уведомления умной поилки Xiaomi Smart Pet Fountain 2

## Назначение

Пакет отслеживает состояние беспроводной поилки **Xiaomi Mijia Smart Pet Water Dispenser 2** (`xiaomi.pet_waterer.70m2`, комната **Кухня**) в Home Assistant и отправляет однократные уведомления в Telegram через общий диспетчер `packages/notifications` (`script.notify_dispatch` / `script.notify_clear`):
- нехватка воды в баке (`p3_info`, уважает тихие часы `23:00–08:00`);
- блокировка насоса (`p3_info`);
- низкий заряд аккумулятора `<= 20%` или флаг `low_battery` при отключённой зарядке (`p2_maintenance`);
- снижение ресурса фильтра `<= 10%` и полное исчерпание `0%` (`p2_maintenance`);
- потеря связи с поилкой более 2 часов (`p2_maintenance`).

## Устройство и сущности-источники

| Объект | Значение |
|---|---|
| Устройство HA | `Умная поилка` (`xiaomi.pet_waterer.70m2`, интеграция `xiaomi_home`, регион `cn`, комната `kukhnia`) |
| Нехватка воды | `binary_sensor.xiaomi_cn_2019475279_70m2_water_shortage_status_p_2_10` |
| Блокировка насоса | `binary_sensor.xiaomi_cn_2019475279_70m2_pump_block_p_9_12` |
| Заряд аккумулятора | `sensor.xiaomi_cn_2019475279_70m2_battery_level_p_5_1`, `binary_sensor.xiaomi_cn_2019475279_70m2_low_battery_p_9_5`, `binary_sensor.xiaomi_cn_2019475279_70m2_usb_insert_state_p_9_6` |
| Фильтр | `sensor.xiaomi_cn_2019475279_70m2_filter_life_level_p_3_1`, `sensor.xiaomi_cn_2019475279_70m2_filter_left_time_p_3_2` |
| Канал уведомлений | Общий диспетчер `script.notify_dispatch` и автоочистка `script.notify_clear` |

## Создаваемые сущности

| Entity ID | Тип | Назначение |
|---|---|---|
| `input_boolean.pet_fountain_water_shortage_warned` | `input_boolean` | Флаг предупреждения о нехватке воды (без `initial:`) |
| `input_boolean.pet_fountain_pump_block_warned` | `input_boolean` | Флаг предупреждения о блокировке насоса (без `initial:`) |
| `input_boolean.pet_fountain_battery_low_warned` | `input_boolean` | Флаг низкого заряда аккумулятора (без `initial:`) |
| `input_boolean.pet_fountain_filter_low_warned` | `input_boolean` | Флаг ресурса фильтра `<= 10%` (без `initial:`) |
| `input_boolean.pet_fountain_filter_empty_warned` | `input_boolean` | Флаг ресурса фильтра `0%` (без `initial:`) |
| `input_boolean.pet_fountain_offline_warned` | `input_boolean` | Флаг офлайна поилки `> 2 ч` (без `initial:`) |
| `automation.pet_fountain_water_shortage_alert` / `*_clear` | `automation` | Алерт и автосброс по нехватке воды |
| `automation.pet_fountain_pump_block_alert` / `*_clear` | `automation` | Алерт и автосброс по блокировке насоса |
| `automation.pet_fountain_battery_low_alert` / `*_clear` | `automation` | Алерт и автосброс по заряду батареи |
| `automation.pet_fountain_filter_low_warning` / `*_empty_alert` / `*_reset_clear` | `automation` | Предупреждение `<= 10%`, алерт `0%` и автосброс фильтра |
| `automation.pet_fountain_offline_watchdog` / `*_clear` | `automation` | Контроль пропадания связи `> 2 ч` и автосброс |

## Установка и обновление

1. Скопировать каталог `packages/pet_fountain/` в `/config/packages/pet_fountain/`.
2. Проверить конфигурацию (`/api/config/core/check_config`).
3. Перезагрузить домены пакета без перезапуска HA Core:
   - `input_boolean.reload`
   - `automation.reload`

## Version

1.0.0 — первичная версия пакета уведомлений для умной поилки Xiaomi Smart Pet Fountain 2.
