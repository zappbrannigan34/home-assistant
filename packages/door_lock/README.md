# Door Lock (`door_lock`) — Локальная BLE-интеграция Xiaomi Sherlock M1 и автооткрытие у двери

## Назначение / Overview

Пакет объединяет:
1. Полностью локальное (без китайских облаков и без пайки) управление замком **Xiaomi Sherlock M1** (`yunshi.lock.s2`, `MAC F0:D6:3F:2F:0A:E4`) через интеграцию `custom_components/sherlock_m1` и Ethernet Bluetooth-мост **`WT32-ETH01 Bluetooth Proxy`** (`192.168.88.215`, у входной двери).
2. Поочерёдное открытие и закрытие замка физической **Bluetooth-кнопкой iTag** (`MAC FF:06:22:30:04:37`, подключена к `WT32-ETH01`, событие `event.wt32_eth01_bluetooth_proxy_knopka_itag_nazhatie`): нажатие открывает закрытый замок, пока мотор крутится (`unlocking`/`locking`, `~8.5–14 с`) повторные нажатия игнорируются (`mode: single`, `max_exceeded: silent`), а сразу после завершения открытия следующее нажатие закрывает замок (без искусственной паузы после остановки мотора).
3. Двухэтапное автоматическое открытие двери по приближению носимых BLE-устройств членов семьи (`zap`, `masy`, `eva` — телефоны, смарт-часы, BLE-брелоки) на базе штатной интеграции **`Private BLE Device`** и готового плагина **`Bermuda BLE Trilateration`**.

---

## Защита от ложного открытия изнутри квартиры (Anti-Inside-Unlock)

Замок **никогда** не реагирует просто на близость телефона или часов к двери внутри дома. Для автооткрытия должны одновременно выполниться условия:

1. **Реальный уход из квартиры (`away → armed`, 3 независимых уровня):** чтобы ловить не только дальние поездки (`> 100 м`), но и поход в магазин в соседнем подъезде/на 1-м этаже (`25–90 м` внутри круга `zone.home`), выход во двор или в ПВЗ, сенсор `binary_sensor.door_lock_<member>_away` переходит в `on` (при отсутствии сигнала телефона у входной двери `WT32-ETH01`), когда выполнено **любое** из трёх условий:
   - трекеры `person.*` / `device_tracker.*` перешли в `not_home` (`> 100 м`);
   - Wi-Fi на смартфоне включён (`wi_fi_state == on`), но телефон отключился от домашней сети `input_text.door_lock_home_wifi_ssids` (`putinvor`);
   - спутниковый GPS показывает удаление от центра квартиры `>= input_number.door_lock_home_gps_radius_m` (`24 м`) с высокой точностью (`gps_accuracy <= 25 м`).
   После выдержки `input_number.door_lock_away_arm_minutes` (`2 мин`) включается разовый взвод `input_boolean.door_lock_<member>_armed = on`. При закрытии замка или потере BLE у двери автоматизация `door_lock_poll_phone_on_door_exit` трижды тихо будит датчики смартфона (`command_update_sensors`), чтобы уход фиксировался сразу даже с выключенным экраном в кармане.
2. **Игнорирование оставленных дома часов/маячков (`stationary_ble_ignore`):** если человек ушёл с телефоном, а смарт-часы оставил на полке в коридоре рядом с `WT32-ETH01`, в момент взвода автоматизация видит, что часы остались в квартире, и заносит их в `input_text.door_lock_stationary_ble_ignore` на время этой прогулки — они не откроют дверь в отсутствие хозяина.
3. **Разовое срабатывание и автосброс:** при подходе взведённого участника снаружи на расстояние `<= input_number.door_lock_unlock_distance_m` (`2.5 м` по `Bermuda BLE`) или `>= input_number.door_lock_unlock_rssi_dbm` (`-68 dBm`) взвод **немедленно сбрасывается в `off`** до вызова `lock.unlock`. Если дверь открыли обычным ключом, взвод сам гасится через `15 минут` домашнего присутствия (`door_lock_disarm_after_settled_home`).
4. **Опциональный видеоконтроль снаружи (`input_boolean.door_lock_require_exterior_person`):** при включении дополнительно требует, чтобы камера Frigate перед входной дверью (`binary_sensor.kvartira_person_occupancy` / `delivery_zone`) видела человека снаружи сейчас или в последние `45 секунд`.

---

## Сущности / Key Entities

### Интеграция `sherlock_m1`
| Entity ID | Тип | Назначение |
|---|---|---|
| `lock.sherlock_m1` | `lock` | Основное управление замком (`lock.lock`, `lock.unlock`, сервис `sherlock_m1.bolt`) |
| `sensor.sherlock_m1_rssi` | `sensor` | Пассивный уровень сигнала BLE замка на прокси (`dBm`) |
| `sensor.sherlock_m1_temperature` | `sensor` | Температура внутри корпуса замка (`°C`, из потока `0x2002`) |
| `sensor.sherlock_m1_battery` | `sensor` | Заряд аккумулятора из MiBeacon `0xFE95` (`%`, при наличии пакета `0x100A`) |
| `sensor.sherlock_m1_last_action` | `sensor` | Последняя выполненная операция (`lock_ok`, `unlock_ok` и др.) |

### Пакет `door_lock_control.yaml`
| Entity ID | Тип | Назначение |
|---|---|---|
| `input_boolean.door_lock_auto_unlock_enabled` | `input_boolean` | Главный рубильник автооткрытия по BLE (по умолчанию выключен до привязки маячков) |
| `input_boolean.door_lock_require_exterior_person` | `input_boolean` | Требовать подтверждение человека перед дверью от камеры `kvartira` |
| `input_boolean.door_lock_notify_on_auto_unlock` | `input_boolean` | Уведомлять через `script.notify_dispatch` (`p3_info`) при автооткрытии |
| `input_boolean.door_lock_zap_armed` / `masy` / `eva` | `input_boolean` | Флаги взвода на возвращение по каждому члену семьи |
| `input_number.door_lock_unlock_distance_m` | `input_number` | Порог дистанции открытия у двери (`м`, реком. `2.0–2.5 м`) |
| `input_number.door_lock_unlock_rssi_dbm` | `input_number` | Порог RSSI для датчиков в `dBm` (реком. `-68 dBm`) |
| `input_number.door_lock_away_arm_minutes` | `input_number` | Выдержка ухода из дома перед взводом (`мин`, реком. `3 мин`) |
| `input_number.door_lock_unlock_cooldown_sec` | `input_number` | Защитная пауза между автооткрытиями (`с`, реком. `90 с`) |
| `input_text.door_lock_<member>_away_trackers` | `input_text` | Список `person.*` / `device_tracker.*` через запятую |
| `input_text.door_lock_<member>_ble_sensors` | `input_text` | Список сенсоров дистанции (`м`) или RSSI (`dBm`) телефонов и часов через запятую |
| `binary_sensor.door_lock_<member>_away` | `binary_sensor` | Расчётный статус отсутствия дома (`zap`, `masy`, `eva`) |
| `sensor.door_lock_approaching_member` | `sensor` | Имя подходящего к двери взведённого участника (`none` / `zap` / `masy` / `eva`) |
| `script.door_lock_close` | `script` | Прямое закрытие замка с 1 нажатия (плитка «Закрыть замок» в шторке Android) |
| `script.door_lock_open` | `script` | Прямое открытие замка с 1 нажатия (плитка «Открыть замок» в шторке Android) |

---

## Как подключить телефоны и часы (Private BLE Device + Bermuda BLE)

1. Достать `16`-байтный ключ `IRK` телефона/часов (iOS/Apple Watch — через Keychain на Mac или ESP32 IRK-сниффер; Android — в приложении Home Assistant Companion включить **BLE Transmitter**, либо в **Bermuda** выбрать статический/iBeacon адрес передатчика Companion App).
2. В Home Assistant открыть **Настройки → Устройства и службы → Добавить интеграцию → Private BLE Device** и вставить `IRK` — появится `device_tracker` и датчики сигнала/дистанции, которые сразу подхватит **Bermuda BLE Trilateration**.
3. Вписать созданные сенсоры дистанции (`sensor.<имя>_distance` от Bermuda или Private BLE, можно несколько через запятую: телефон + часы) в:
   - `input_text.door_lock_zap_ble_sensors`
   - `input_text.door_lock_masy_ble_sensors`
   - `input_text.door_lock_eva_ble_sensors`
   *(Перезагрузка HA и правка YAML не требуются.)*
4. После установки замка и `WT32-ETH01` на входную дверь включить `input_boolean.door_lock_auto_unlock_enabled` (и по желанию `input_boolean.door_lock_require_exterior_person`).

## Version
- **2.1.0** (`2026-12-10`) — трёхуровневая защита по итогам 6-дневного реплея (`71 МБ` реальных логов HA) и независимого adversarial-аудита (`tests/test_door_lock_state_machine.py`, `27/27 PASS`): добавлены персистентные `input_datetime.door_lock_{zap,masy,eva}_last_arrival` и `door_lock_last_exterior_activity` + автоматизация `door_lock_track_exterior_activity`; запрещён повторный взвод по протухшему (stale) `not_home`/`Wi-Fi` после подтверждённого прихода (инвариант I6 — полностью закрывает цикл ложных открытий при зависании HA Companion App); добавлено физическое подтверждение внешней стороны двери по `binary_sensor.kvartira_motion` / `person_occupancy` с каузальными окнами и fail-open при отказе камеры (инвариант I7 — закрывает и ночной/дневной РЭБ GPS-спуфинг при выключенном Wi-Fi, и ложные открытия изнутри квартиры); исправлена гонка снятия взвода во время `locking`/cooldown и восстановление взвода после рестарта HA (`not_from: ["on"]`).
- **2.0.0** (`2026-12-04`) — полная переработка конечного автомата автооткрытия по результатам 48-часовой симуляции реальных логов и независимого adversarial-аудита (`tests/test_door_lock_state_machine.py`, `17/17 PASS`): активный домашний Wi-Fi `putinvor` абсолютно перекрывает GPS-дрейф и московский GPS-спуфинг (`14–16 км`), ночное засыпание Wi-Fi в спальне и `<unknown ssid>` больше не взводят уход, `delay` заменён на нативный непрерывный триггер `for: minutes:` (сброс при любом `off`/`unavailable`), совместный приход переведён на `mode: queued` с живым перечитыванием `cooldown`/`armed` и атомарным `script.door_lock_disarm_present_members` (до и после мотора + при закрытии двери и через 3 мин на `putinvor`), а также добавлен триггер камеры Frigate от залипания.
- **1.0.10** (`2026-12-03`) — устранён ночной фантомный клик кнопки iTag при кратковременном обрыве радиосвязи с `WT32-ETH01`: в `esphome/wt32-eth01.yaml` в `on_value:` датчика `0xFFE1` добавлен фильтр `!std::isnan(x) && id(itag_connected).state` (исключает импульс от `publish_state(NAN)` на `ESP_GATTC_DISCONNECT_EVT`), а в `automation.door_lock_ble_button_unlock` добавлена обязательная проверка `knopka_itag_sviaz == 'on'` со стажем стабильного соединения `> 2.5 с`.
- **1.0.9** (`2026-12-02`) — исправлен пропуск взвода при походе в магазин рядом с домом (`30–46 м` внутри 100-метровой зоны `zone.home`): включены датчики Wi-Fi на всех 3 смартфонах, `binary_sensor.door_lock_<member>_away` переведён на трёхуровневую проверку (отключение от домашнего Wi-Fi `putinvor` + точный спутниковый GPS `>= 24 м` + `zone.home`), добавлен тихий опрос датчиков при выходе за дверь (`door_lock_poll_phone_on_door_exit`), прямой триггер `Bermuda BLE` без 2-секундной задержки и снятие взвода второго участника при совместном возвращении домой; выдержка ухода снижена до `2 мин`.
- **1.0.8** (`2026-12-02`) — кнопка iTag переведена на чередование открытие ↔ закрытие (`lock.unlock` / `lock.lock`) и убраны лишние задержки `4 с` + `10 с` после завершения работы мотора: кнопка игнорирует нажатия ровно пока замок крутится (`unlocking`/`locking`) и сразу готова к обратному действию после остановки мотора.
- **1.0.7** (`2026-12-01`) — включён локальный BLE-приёмник кнопки iTag (`FF:06:22:30:04:37`) в `ack-notifications-bridge` на `ZAPPC` (после переноса `WT32-ETH01` к входной двери сигнал кнопки из комнаты падал до `-94 dBm` и рвался); `automation.door_lock_ble_button_unlock` теперь принимает клики с обоих приёмников (`ZAPPC` в комнате и `WT32-ETH01` у двери).
- **1.0.6** (`2026-12-01`) — добавлены раздельные скрипты `script.door_lock_close` («Закрыть замок») и `script.door_lock_open` («Открыть замок») с блокировкой на время BLE-цикла для двух отдельных плиток быстрых настроек Android (чтобы ручное открытие сенсорным слайдером или ключом не мешало закрытию с одного нажатия), а также включён `assumed_state = True` в `custom_components/sherlock_m1/lock.py`.
- **1.0.5** (`2026-12-01`) — подключён смартфон `eva` (`Samsung Galaxy A35 5G SM-A356E`) в Home Assistant Companion (`2026.11.1 full`), `Bermuda BLE` (`sensor.bermuda_4fcfd8f4b17d4f89a7eaedbc7cbb23a2_100_40004_distance`, режим `balanced` / `high`, сняты фоновые ограничения One UI 7.0 / Doze / App Hibernation) и двухэтапный контур автооткрытия `door_lock` для всех 3 членов семьи (`zap`, `masy`, `eva`).
- **1.0.4** (`2026-12-01`) — подключён смартфон `masy` (`Samsung Galaxy A56 SM-A566B`) в `Bermuda BLE` (`sensor.bermuda_8779e4cd780b454fba48c48a719d242c_100_40004_distance`, режим `balanced` / `high`, сняты фоновые ограничения One UI / Doze / App Hibernation), исправлено разделение `device_trackers` между `person.zap` и `person.masy`, добавлен тихий автозапуск BLE-передатчика для `masy` при уходе и входе в домашнюю GPS-зону.
- **1.0.3** (`2026-12-01`) — Bluetooth-кнопка iTag (`WT32-ETH01`) отвязана от `ack_reminders` и переведена на открытие замка `lock.sherlock_m1` (`automation.door_lock_ble_button_unlock`) с блокировкой повторных нажатий на время `~14–18 с` BLE-сессии и поворота мотора, `4 с` выдержкой закрытия GATT и синхронизацией со взводом автооткрытия.
- **1.0.2** (`2026-12-01`) — замок `lock.sherlock_m1` проброшен в Умный дом Яндекса (комната «Прихожая», имена `Замок`, `Дверь`, `Входная дверь`, тип `devices.types.openable`) с умением `custom_ranges.open` (`0..100`) для нативных команд «Алиса, открой/закрой дверь (замок)» без сценариев и с `slow: true` без 3-секундного таймаута.
- **1.0.1** (`2026-12-01`) — увеличено окно прихода во двор до `15 мин` и добавлен тихий автозапуск BLE-передатчика (`door_lock_wake_ble_on_geofence_entry`) при входе в домашнюю GPS-зону на случай перезагрузки смартфона вне дома.
- **1.0.0** (`2026-11-30`) — первичная реализация локального драйвера `custom_components/sherlock_m1` и двухэтапного контура автооткрытия `packages/door_lock`.
