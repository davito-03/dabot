# Sistema Económico Nativo «Langosta» para Dabot 🦞

## 1. Resumen Ejecutivo y Arquitectura

El **Sistema Económico Langosta** es una arquitectura económica modular, persistente y multi-comunidad diseñada desde cero específicamente para **Dabot**, con estricto aislamiento entre servidores de Discord, cero dependencia de datos heredados o externos, y paridad funcional inspirada en las mejores mecánicas de economía y MMO.

### Principios Fundamentales
1. **Aislamiento Absoluto por Servidor (`guild_id`):** Todas las tablas, consultas, transacciones y configuraciones exigen explícitamente un `guild_id` válido. Si una operación carece de contexto de servidor, se rechaza inmediatamente (`GuildContextRequiredError`) evitando cualquier fuga hacia una economía global compartida.
2. **Moneda Nativa Predeterminada:** **«langostitas»** con el emoji **🦞**.
3. **Personalización Total por Comunidad:** Cada servidor puede configurar su propio nombre de moneda (plural y singular), símbolo/emoji y parámetros económicos mediante `/eco config`.
4. **Contabilidad Atómica y Doble Partida:** Toda mutación de saldo (`modify_balance`, transferencias, compras, apuestas) utiliza comprobaciones atómicas en SQL (`WHERE wallet + delta >= 0`), evitando condiciones de carrera, duplicación de recompensas y descubiertos negativos.
5. **Máquina de Estados y Resistencia a Reinicios:** Las partidas de azar, duelos PvP y depósitos a plazo fijo persisten su estado en base de datos. El motor de recuperación (`recover_interrupted_tables`) audita y reembolsa mesas huérfanas en caso de reinicio imprevisto.

---

## 2. Inventario de Módulos (`utils/economy/`)

El núcleo económico se encuentra desacoplado en el paquete modular `utils/economy/`:

| Módulo | Responsabilidad | Funciones Principales |
| :--- | :--- | :--- |
| `errors.py` | Jerarquía tipada de excepciones | `GuildContextRequiredError`, `InsufficientFundsError`, `CooldownActiveError`, `UserJailedError`, `LimitExceededError` |
| `config.py` | Configuración por servidor y formateo | `get_guild_economy_config`, `set_guild_economy_config`, `format_currency`, `validate_guild_context` |
| `schema.py` | DDL idempotente y migración de 34 tablas | `ensure_economy_schema` |
| `ledger.py` | Núcleo monetario, banco, transferencias y cárcel | `get_balance`, `modify_balance`, `deposit_bank`, `withdraw_bank`, `transfer_money`, `jail_user`, `pay_bail`, `get_leaderboard` |
| `activities.py` | Recompensas periódicas, trabajos y delitos | `claim_daily`, `claim_weekly`, `do_work`, `do_crime`, `do_rob`, `do_beg` |
| `store.py` | Tienda configurable e inventario | `get_store_catalog`, `get_user_inventory`, `buy_item`, `sell_item`, `use_item`, `give_user_item` |
| `market.py` | Mercado P2P entre usuarios | `list_market_item`, `get_market_listings`, `buy_market_listing`, `cancel_market_listing` |
| `properties.py` | Bienes inmuebles y rigs de minería | `buy_property`, `upgrade_property`, `collect_property_rent`, `buy_miner`, `claim_miner_revenue` |
| `loans.py` | Préstamos bancarios y depósitos a plazo | `take_loan`, `repay_loan`, `create_fixed_deposit`, `withdraw_fixed_deposit` |
| `gangs.py` | Sindicatos/Bandas, bóveda compartida | `create_gang`, `deposit_gang_vault`, `withdraw_gang_vault`, `join_gang`, `leave_gang`, `upgrade_gang` |
| `trading.py` | Mercado bursátil, órdenes límite y futuros | `get_market_assets`, `buy_asset_market`, `create_limit_order`, `open_futures_position`, `close_futures_position`, `check_futures_liquidations` |
| `casino.py` | Apuestas persistentes, Blackjack y Jackpot | `play_coinflip`, `play_roulette`, `start_blackjack_game`, `action_blackjack`, `create_pvp_duel`, `recover_interrupted_tables` |
| `pets.py` | Safari oceánico, criaturas y buffs pasivos | `go_safari`, `get_user_pets`, `set_active_pet`, `feed_pet`, `get_active_pet_buffs`, `get_pokedex` |
| `missions.py` | Misiones diarias, logros y títulos | `ensure_daily_missions`, `track_mission_progress`, `claim_mission_reward`, `unlock_achievement`, `equip_title` |

---

## 3. Esquema Relacional de Base de Datos

El sistema implementa 34 tablas con índices compuestos `(guild_id, ...)`:
- **Identidad y Configuración:** `economy_configs`, `economy`, `economy_transactions`.
- **Comercio:** `shop_items`, `user_inventory`, `item_daily_purchases`, `market_listings`.
- **Producción:** `properties`, `crypto_miners`.
- **Banca:** `loans`, `bank_fixed_deposits`.
- **Sindicatos/Bandas:** `gangs`, `gang_members`, `gang_upgrades`, `gang_territories`, `gang_contracts`, `gang_transactions`.
- **Mercado Financiero:** `asset_prices`, `user_portfolio`, `trading_orders`, `trading_futures`, `daily_dividends_log`.
- **Casino:** `casino_jackpot`, `casino_active_tables`.
- **Mascotas y Progresión:** `user_pets`, `user_pokedex`, `user_missions`, `user_achievements`, `user_titles`, `user_title_equipped`.

---

## 4. Comandos de Discord

### Comandos de Economía General (`/eco`)
- `/eco bal`: Consulta cartera, banco, patrimonio neto y racha diaria.
- `/eco perfil`: Muestra estadísticas detalladas, estadísticas semanales y estado penitenciario.
- `/eco work`: Trabaja en oficios marinos tematizados (cooldown configurable).
- `/eco daily`: Reclama la racha diaria de langostitas.
- `/eco weekly`: Reclama el subsidio semanal del servidor.
- `/eco pagar <usuario> <cantidad>`: Transferencia atómica directa.
- `/eco depositar <cantidad>`: Ingreso en el banco (-1 para todo).
- `/eco retirar <cantidad>`: Retiro de fondos bancarios.
- `/eco top`: Ranking de mayores fortunas de la comunidad.
- `/eco config`: **(Staff)** Configura nombre, símbolo, recompensas y estado de la economía local.
- `/eco dar` / `/eco quitar`: **(Staff)** Concesión o deducción administrativa auditada.
- `/eco prestamo` / `/eco deuda`: Solicita y amortiza préstamos bancarios.
- `/eco plazo-fijo`: Crea certificados de depósito con rentabilidad garantizada (3, 7, 14, 30 días).

### Comandos de Mascotas y Safari (`/mascotas`)
- `/mascotas safari [usar_trampa]`: Incursión al arrecife para avistar y atrapar criaturas marinas.
- `/mascotas lista`: Visualiza todas tus mascotas capturadas y sus niveles.
- `/mascotas equipar <id>`: Selecciona tu compañero activo para activar sus ventajas (+trabajo, +defensa, +intereses).
- `/mascotas alimentar <id>`: Alimenta a tu mascota para otorgarle experiencia y subirla de nivel.
- `/mascotas pokedex`: Consulta el progreso del catálogo biológico marino descubierto.

### Comandos de Misiones y Progresión (`/misiones`)
- `/misiones diarias`: Visualiza tus 3 objetivos diarios generados dinámicamente.
- `/misiones reclamar <id>`: Cobra de forma idempotente las recompensas conseguidas.
- `/misiones logros`: Galería de hitos y títulos honoríficos.
- `/misiones titulo <nombre>`: Equipa un título honorífico desbloqueado.

### Comandos de Casino (`/casino`)
- `/casino coinflip <apuesta> <lado>`: Apuesta rápida a cara o cruz.
- `/casino ruleta <apuesta> <color>`: Ruleta europea (rojo, negro, verde).
- `/casino blackjack <apuesta>`: Partida interactiva de Blackjack contra la casa (Hit, Stand, Double Down, Payout 3:2).
- `/casino rusa-duelo <rival> <apuesta>`: Duelo PvP de ruleta rusa con retención segura de fondos.

## 4. Mercado Financiero Estocástico vs Precios Externos

> [!NOTE]
> **Modelo Estocástico Interno:** El mercado bursátil y criptográfico del Sistema Langosta (`utils/economy/trading.py`) implementa un modelo matemático estocástico autónomo basado en **Movimiento Browniano Geométrico acotado con reversión a la media** (Bounded Geometric Brownian Motion with Mean Reversion).
> **No depende de feeds externos ni APIs de terceros:** Los activos transaccionables (`LOBSTER`, `REEF`, `DABOT`, `PEARL`, `SHELL`) son instrumentos virtuales internos cuyos precios fluctúan con deriva `drift = 0.001`, volatilidad calibrada (`vol = 0.02 - 0.14`) y perturbaciones gaussianas `random.gauss(0, vol)`.
> Esta decisión de diseño garantiza:
> 1. Cero puntos únicos de fallo por conectividad o cuotas de API de terceros.
> 2. Total determinismo y aislamiento por servidor (`guild_id`).
> 3. Ejecución instantánea y atómica de órdenes límite y liquidaciones de futuros apalancados.

---

## 5. Inventario Completo de Comandos Slash, Parámetros y Permisos

Todos los comandos están agrupados en cogs modulares integrados en Dabot:

### 1. Núcleo Económico (`/eco`)
| Comando | Parámetros | Permisos | Descripción | Cooldown / Límites |
| :--- | :--- | :--- | :--- | :--- |
| `/eco bal` | `[usuario]` | Todos | Consulta cartera, banco y patrimonio neto | Sin cooldown |
| `/eco perfil` | `[usuario]` | Todos | Muestra historial, racha y estado penitenciario | Sin cooldown |
| `/eco work` | Ninguno | Todos | Trabaja en actividades temáticas marinas | 1 hora (3600s), Recompensa: 150-450 |
| `/eco crime` | Ninguno | Todos | Intenta cometer un delito en el arrecife | 2 horas (7200s), Éxito: ~60% |
| `/eco rob` | `<usuario>` | Todos | Intenta sustraer fondos de la cartera del objetivo | 4 horas (14400s), Máx: 25% cartera rival |
| `/eco beg` | Ninguno | Todos | Pide limosna en el muelle | 30 min (1800s), Recompensa: 10-100 |
| `/eco daily` | Ninguno | Todos | Cobra recompensa diaria con multiplicador de racha | 24 horas (86400s), Base: 1000 |
| `/eco weekly` | Ninguno | Todos | Cobra el subsidio semanal del servidor | 7 días (604800s), Base: 5000 |
| `/eco pagar` | `<usuario> <cantidad>` | Todos | Transferencia directa atómica entre carteras | Tasa de transferencia: 5% por defecto |
| `/eco depositar`| `<cantidad>` | Todos | Ingresa fondos de cartera en cuenta bancaria | -1 deposita el 100% |
| `/eco retirar` | `<cantidad>` | Todos | Retira fondos del banco a la cartera | -1 retira el 100% |
| `/eco top` | `[criterio]` | Todos | Tabla de clasificación de mayores fortunas locales | Top 10 del servidor |
| `/eco prestamo`| `<cantidad> [dias]` | Todos | Solicita préstamo bancario (interés 10% base) | Máx 1 préstamo activo simultáneo |
| `/eco deuda` | `[cantidad]` | Todos | Amortiza deuda pendiente parcial o totalmente | Débito atómico con cancelación de pagaré |
| `/eco plazo-fijo`| `<cantidad> <dias>`| Todos | Certificado de depósito (3, 7, 14, 30 días) | Interés compuesto garantizado al vencimiento |
| `/eco config` | `[clave] [valor]` | `Administrator` | Personaliza nombre, emoji, tasas y límites locales | Exclusivo administradores y staff autorizado |
| `/eco dar` | `<usuario> <cantidad>`| `Administrator` | Concesión administrativa auditada en el libro mayor | Exclusivo staff |
| `/eco quitar` | `<usuario> <cantidad>`| `Administrator` | Deducción administrativa forzada | Exclusivo staff |

### 2. Comercio e Inventario (`/tienda`, `/inventario`, `/mercado`)
| Comando | Parámetros | Permisos | Descripción |
| :--- | :--- | :--- | :--- |
| `/tienda lista` | `[categoria]` | Todos | Explora catálogo local de consumibles, herramientas y roles |
| `/tienda comprar`| `<item_id> [cantidad]` | Todos | Compra de artículos con verificación de límites diarios |
| `/inventario` | `[usuario]` | Todos | Lista artículos poseídos sincronizados con `economy.inventory` |
| `/inventario usar`| `<item_id>` | Todos | Aplica consumibles (ej. Café Marino resetea cooldown de trabajo) |
| `/mercado lista`| Ninguno | Todos | Muestra ofertas P2P activas en el tablón comunitario |
| `/mercado vender`| `<item_id> <cant> <precio>`| Todos | Coloca artículo en venta P2P con custodia de inventario |
| `/mercado comprar`| `<listing_id>` | Todos | Compra artículo de otro usuario (aplica 5% de tasa de mercado) |
| `/mercado cancelar`| `<listing_id>` | Propietario | Cancela oferta y restituye los artículos en custodia |

### 3. Propiedades y Bienes Inmuebles (`/propiedades`)
| Comando | Parámetros | Permisos | Descripción |
| :--- | :--- | :--- | :--- |
| `/propiedades lista` | Ninguno | Todos | Catálogo de tipos de inmuebles (Estudio, Mansión, etc.) |
| `/propiedades comprar`| `<tipo>` | Todos | Adquiere propiedad inmobiliaria |
| `/propiedades mejorar`| `<tipo>` | Todos | Aumenta el nivel del inmueble para multiplicar el alquiler |
| `/propiedades cobrar` | Ninguno | Todos | Recolecta rentas acumuladas por hora de forma pasiva |

### 4. Minería Marina y Rigs (`/mineria`)
| Comando | Parámetros | Permisos | Descripción |
| :--- | :--- | :--- | :--- |
| `/mineria comprar` | `<tier>` | Todos | Instala rig de extracción cripto |
| `/mineria overclock` | Ninguno | Todos | Incrementa temporalmente la tasa de hashrate |
| `/mineria cobrar` | Ninguno | Todos | Reclama recompensas minadas de forma continua |

### 5. Sindicatos y Bandas (`/bandas`)
| Comando | Parámetros | Permisos | Descripción |
| :--- | :--- | :--- | :--- |
| `/bandas crear` | `<nombre> <tag> [desc]` | Todos | Funda una banda comunitaria (tasa de creación 10,000) |
| `/bandas depositar`| `<cantidad>` | Miembros | Deposita langostitas en la bóveda común |
| `/bandas retirar` | `<cantidad>` | Líder/Oficial | Retira fondos de la bóveda para operaciones de sindicato |
| `/bandas mejorar` | `<mejora>` | Líder | Mejora la bóveda, capacidad de miembros o defensas |
| `/bandas info` | `[nombre]` | Todos | Inspecciona balance, nivel, territorios y miembros |

### 6. Bolsa y Finanzas (`/bolsa`)
| Comando | Parámetros | Permisos | Descripción |
| :--- | :--- | :--- | :--- |
| `/bolsa mercado` | Ninguno | Todos | Cotizaciones en tiempo real de los 5 activos estocásticos |
| `/bolsa comprar` | `<simbolo> <acciones>` | Todos | Compra spot a precio de mercado |
| `/bolsa vender` | `<simbolo> <acciones>` | Todos | Venta spot con abono inmediato de ingresos |
| `/bolsa orden-limite`| `<simbolo> <tipo> <acciones> <precio>` | Todos | Coloca orden `buy_limit` o `sell_limit` con fondos en custodia |
| `/bolsa cancelar` | `<orden_id>` | Propietario | Cancela orden pendiente y libera fondos/acciones bloqueados |
| `/bolsa futuros-abrir`| `<simbolo> <tipo> <colateral> <apalancamiento>` | Todos | Abre posición apalancada long/short (1x - 10x) |
| `/bolsa futuros-cerrar`| `<posicion_id>` | Propietario | Cierra futuros liquidando PnL contra el colateral |
| `/bolsa dividendos` | Ninguno | `Administrator` / Cron | Distribuye el 1% de dividendos diarios a tenedores de acciones |

### 7. Casino y Azar (`/casino`)
| Comando | Parámetros | Permisos | Descripción |
| :--- | :--- | :--- | :--- |
| `/casino coinflip` | `<apuesta> <cara|cruz>` | Todos | Moneda individual rápida (payout 2x, 5% de pérdidas al bote) |
| `/casino ruleta` | `<apuesta> <tipo>` | Todos | Ruleta europea (rojo/negro/par/impar x2, número exacto x36) |
| `/casino blackjack`| `<apuesta>` | Todos | Partida interactiva con botones (Pedir, Plantarse, Doblar, Payout 3:2) |
| `/casino rusa-duelo`| `<rival> <apuesta>` | Todos | Duelo PvP con aceptación interactiva y reembolso ante timeout |
| `/casino bote` | Ninguno | Todos | Consulta el jackpot progresivo acumulado de la comunidad |

### 8. Mascotas y Safari (`/mascotas`)
| Comando | Parámetros | Permisos | Descripción |
| :--- | :--- | :--- | :--- |
| `/mascotas safari` | `[trampa]` | Todos | Expedición de captura submarina con ratios de rareza |
| `/mascotas lista` | Ninguno | Todos | Catálogo de criaturas capturadas y niveles |
| `/mascotas equipar`| `<mascota_id>` | Todos | Activa acompañante para recibir buffs de trabajo y rentas |
| `/mascotas alimentar`| `<mascota_id>`| Todos | Proporciona experiencia a la mascota para subirla de nivel |
| `/mascotas pokedex` | Ninguno | Todos | Progreso del compendio biológico marino del servidor |

### 9. Misiones y Progresión (`/misiones`)
| Comando | Parámetros | Permisos | Descripción |
| :--- | :--- | :--- | :--- |
| `/misiones diarias` | Ninguno | Todos | Consulta 3 misiones diarias activas generadas por usuario |
| `/misiones reclamar`| `<mision_id>` | Todos | Cobro atómico e idempotente de recompensas de misión |
| `/misiones logros` | Ninguno | Todos | Panel de hitos desbloqueados y títulos obtenidos |
| `/misiones titulo` | `<titulo_id>` | Todos | Equipa título honorífico en el perfil del usuario |

---

## 6. Resultados de Verificación y Auditoría Preproducción

El sistema ha sido sometido a tres rondas de pruebas rigurosas, incluyendo pruebas unitarias, auditoría adversarial y validación preproducción de extremo a extremo:

### Métricas de Validación
- **Suite del Bot de Discord:** **115 pruebas superadas, 0 fallos, 1 omitida** (la prueba del dashboard web).
- **Suite de la API y Dashboard Web:** **1 prueba superada, 0 fallos** (ejecutada en entorno aislado FastAPI: `tests/test_dashboard_features.py`).
- **Total Combinado:** **116 pruebas superadas (100% de éxito)**.

### Cobertura de Verificaciones Preproducción (`tests/test_preproduction_validation.py`)
1. **Arranque desde cero:** Base de datos completamente limpia inicializada con `Database.setup()` y `ensure_economy_schema()`. Cero errores de tablas faltantes, triggers bidireccionales (`user_inventory` <-> `economy.inventory`) y migración idempotente.
2. **Flujos económicos integrados (11 fases completas):**
   - Creación de cuenta y balance inicial.
   - Transferencia P2P directa con retención del 5% de tasa.
   - Tienda, compra y consumo de artículo (`Café Marino`) con reseteo de cooldown de trabajo.
   - Tablón P2P con publicación, compra, tasa de mercado y cancelación con devolución de inventario.
   - Préstamos bancarios con amortizaciones parciales y totales.
   - Depósito a plazo fijo con simulación de vencimiento y cobro de intereses.
   - Propiedades inmobiliarias con cobro de rentas acumuladas.
   - Sindicatos/Bandas con fundación, depósito/retiro de bóveda y mejora de infraestructura.
   - Misiones diarias con seguimiento de progreso y cobro idempotente.
   - Mercado financiero estocástico con colocación de orden límite, ejecución automática tras fluctuación y distribución de dividendos diarios.
   - Casino con coinflip, ruleta europea e inicialización consistente del bote progresivo.
   - **Invariante contable estricto:** `wallet + bank == sum(net_deltas)` verificado tras cada una de las 11 fases.
3. **Resistencia a fallos y concurrencia:**
   - 8 hilos concurrentes transfiriendo dinero simultáneamente con `asyncio.to_thread()` y conexiones independientes de SQLite: cero bloqueos, cero saldos negativos.
   - Recuperación automática de mesas de casino huérfanas tras caída del bot (`recover_interrupted_tables`).
   - Rollback atómico ante excepciones intermedias en transacciones multi-paso.
4. **Vistas e Interacciones de Discord:**
   - `BlackjackView` y `DuelAcceptView` probadas con simulaciones de botones: rechazo de intrusos no autorizados, cobro correcto de ganancias y reembolso íntegro ante timeout.

---

## 7. Procedimiento de Pruebas en Servidor de Discord Privado (Staging Runbook)

Para validar el sistema en un servidor de pruebas privado de Discord antes del despliegue en producción:

1. **Creación de Servidor de Staging:**
   - Crear un servidor privado de Discord sin usuarios externos.
   - Invitar a una instancia de Dabot configurada con un bot token de desarrollo (`DISCORD_TOKEN_DEV`).

2. **Configuración Inicial:**
   - Ejecutar `/eco config` para verificar que la configuración se cree con los valores por defecto (`langostitas`, `🦞`).
   - Cambiar opcionalmente el nombre de la moneda a un valor de prueba: `/eco config currency_name "perlas" currency_emoji "⚪"`.

3. **Recorrido del Checklist Funcional:**
   - [ ] `/eco daily` y `/eco work` para obtener saldo inicial.
   - [ ] `/eco pagar` a una cuenta secundaria de prueba.
   - [ ] `/tienda lista` y `/tienda comprar cafe_marino`.
   - [ ] `/inventario usar cafe_marino` y comprobar que resetea `/eco work`.
   - [ ] `/casino blackjack 500` e interactuar con los botones «Hit» y «Stand».
   - [ ] `/bolsa mercado` y `/bolsa comprar LOBSTER 1`.
   - [ ] `/misiones diarias` y comprobar el incremento de progreso.
   - [ ] `/eco prestamo 1000` y `/eco deuda 1100`.

4. **Verificación de Invariantes y Despliegue Final:**
   - Comprobar que `/opt/dabot` y los contenedores de producción continúan inalterados.
   - Proceder al despliegue en producción mediante el merge formal de la rama `feature/langosta-economy`.
