/**
 * @file
 * @brief HTTP-обработчики игры с хранением в PostgreSQL и кешем Redis.
 * @details Объявляет регистрацию маршрутов и асинхронные операции над партиями.
 */
#pragma once

#include <drogon/HttpRequest.h>
#include <drogon/HttpResponse.h>
#include <drogon/nosql/RedisClient.h>
#include <drogon/orm/DbClient.h>
#include <drogon/utils/coroutine.h>
#include <json/value.h>

#include <atomic>
#include <cstdint>
#include <memory>
#include <optional>
#include <string>
#include <string_view>

#include "shls/game_state.h"

namespace mini_checkers {

/**
 * @brief Обрабатывает игровые запросы, чтение кеша и транзакционную запись событий в outbox.
 * @details PostgreSQL хранит состояние и события одной атомарной операции.
 * После записи обработчик инвалидирует кеш; публикацию в RabbitMQ выполняет
 * EventPublisher независимо от HTTP-ответа. Для записи в игру нужен bearer-ключ
 * роли player, для назначения ролей — admin. Отсутствующий
 * или недействительный ключ даёт HTTP 401, недостаточная роль — HTTP 403.
 * Ход и завершение партии дополнительно требуют токен стороны X-Player-Token
 * того же пользователя, который занял сторону.
 * @note Объект должен существовать всё время обслуживания зарегистрированных
 * маршрутов: обработчики Drogon сохраняют указатель this.
 */
class GameApi {
 public:
  /**
   * @brief Задаёт клиенты хранилищ и время жизни кеша в секундах.
   * @param[in] db Ненулевой клиент PostgreSQL для партий и outbox.
   * @param[in] redis Клиент Redis; nullptr отключает кеширование.
   * @param[in] cache_ttl_seconds Положительное время жизни записи кеша.
   * @note Конструктор не создаёт схему и не регистрирует маршруты.
   */
  GameApi(drogon::orm::DbClientPtr db, drogon::nosql::RedisClientPtr redis,
          int cache_ttl_seconds);

  /**
   * @brief Применяет файл SQL-схемы; передаёт ошибки чтения и БД вызывающему коду.
   * @param[in] path Путь к непустому SQL-файлу; относительный путь считается от рабочего каталога.
   * @throws std::runtime_error Если файл не открывается, не читается или пуст.
   * @throws drogon::orm::DrogonDbException Если выполнение SQL завершилось ошибкой.
   * @note Выполняет блокирующий запрос; вызывается при запуске до обслуживания HTTP.
   */
  void CreateSchema(const std::string& path);

  /**
   * @brief Регистрирует маршруты игр, таблицы лидеров и администрирования пользователей.
   * @note Вызывается один раз до запуска Drogon. Внешний префикс /api добавляет прокси.
   */
  void RegisterRoutes();

  /// @brief Регистрирует GET /metrics для TCP-соединений с IP Prometheus.
  void RegisterMetrics(const std::string& prometheus_ip);

 private:
  /// @brief Указатель с совместным владением на HTTP-ответ обработчика.
  using Response = drogon::HttpResponsePtr;
  /// @brief Указатель с совместным владением на входящий HTTP-запрос.
  using Request = drogon::HttpRequestPtr;

  /// @brief Ответ с указанным HTTP-кодом и телом JSON.
  static Response JsonResponse(drogon::HttpStatusCode code, const Json::Value& body);
  /// @brief Ошибка в общем формате API.
  static Response ErrorResponse(drogon::HttpStatusCode code, std::string_view message);
  /// @brief Проверяет формат UUID и приводит буквы к нижнему регистру.
  static std::optional<std::string> NormalizeGameId(std::string id);
  /// @brief Одинаковый ответ для неизвестной партии и неверного UUID.
  static Response GameNotFound();
  /// @brief Возвращает HTTP 409 при конфликте версий партии.
  static Response GameChanged();
  /// @brief Записывает причину ошибки БД в журнал и возвращает HTTP 503.
  static Response ServiceUnavailable(const std::string& reason);

  /// @brief Выдаёт случайный ключ из 32 байт в шестнадцатеричной записи.
  static std::string NewToken();
  /// @brief Возвращает SHA-256 ключа для хранения и поиска.
  static std::string HashToken(const std::string& token);
  /// @brief Возвращает хеш bearer-ключа или пустую строку для неверного заголовка.
  static std::string BearerHash(const Request& request);
  /// @brief HTTP 401 с заголовком WWW-Authenticate.
  static Response BearerRequired();
  /// @brief Проверяет формат имени учётной записи.
  static bool ValidUsername(const std::string& name);

  /// @brief Владелец ключа. У бывших зрителей роли нет.
  struct Account {
    std::string username;             ///< Имя владельца ключа.
    std::optional<std::string> role;  ///< Текущая роль, если назначена.
    bool banned = false;              ///< Действует ли блокировка.
  };

  /// @brief Находит владельца ключа без проверки прав. Возвращает ошибку или nullptr.
  drogon::Task<Response> Authenticate(const std::string& token_hash, Account& account);

  /// @brief Действие, для которого проверяются права владельца ключа.
  enum class Access {
    kPlay,      ///< Создание и изменение партии.
    kRegister,  ///< Выдача ключа новой учётной записи.
    kModerate,  ///< Блокировка участника до рассмотрения случая.
    kAdmin      ///< Назначение ролей и другие действия администратора.
  };

  /// @brief Проверяет ключ и роль. При успехе заполняет запрошенное имя и возвращает nullptr.
  drogon::Task<Response> CheckAccess(std::string token_hash, Access access,
                                     std::string* username = nullptr);
  /// @brief Возвращает администратору имена пользователей, их роли и статус блокировки.
  drogon::Task<Response> ListUsers(Request request);
  /// @brief Создаёт пользователя. Регистратор может выдать ключ только новому игроку.
  drogon::Task<Response> CreateUser(Request request);
  /// @brief Изменяет роль пользователя. Администратор сохраняет свою роль.
  drogon::Task<Response> ChangeRole(Request request, std::string username);

  /// @brief Идентификатор запроса для всех событий одной операции.
  static std::string RequestId(const Request& request);
  /// @brief Блокирует выбранную сторону активной игры до разбирательства.
  drogon::Task<Response> BanPlayer(Request request, std::string game_id);
  /// @brief Сбрасывает кеш закрытых партий и возвращает запись блокировки.
  drogon::Task<Response> BanResponse(Json::Value ban);
  /// @brief Возвращает историю блокировок с фильтрами по игроку и состоянию.
  drogon::Task<Response> ListBans(Request request);
  /// @brief Блокирует игрока по имени на срок или бессрочно по решению администратора.
  drogon::Task<Response> CreateBan(Request request);
  /// @brief Назначает срок, подтверждает бессрочный бан или снимает блокировку.
  drogon::Task<Response> ReviewBan(Request request, std::string id);

  /**
   * @brief Создаёт ожидающую партию и выдаёт токен белых.
   * @param[in] request HTTP-запрос; X-Request-Id используется для связи с событием.
   * @return Задача с JSON-ответом: 201 с game_id, game, side и player_token;
   * 503 при ошибке PostgreSQL.
   * @throws std::runtime_error Если не удалось сгенерировать секретный токен.
   * @note Партия, хеш токена и событие game.created записываются атомарно.
   * Исходный токен возвращается клиенту, в БД сохраняется только его хеш.
   */
  drogon::Task<Response> CreateGame(Request request);

  /**
   * @brief Присоединяет игрока к ожидающей партии и выдаёт токен чёрных.
   * @param[in] request HTTP-запрос с необязательным X-Request-Id.
   * @param[in] game_id UUID партии из маршрута; нормализуется к нижнему регистру.
   * @return Задача с JSON-ответом: 200 с позицией и реквизитами игрока, 404 для неверного
   * или отсутствующего UUID, 409 для не ожидающей партии, 503 при ошибке БД.
   * @throws std::runtime_error Если не удалось сгенерировать секретный токен.
   * @note Условное обновление статуса позволяет присоединиться только одному сопернику.
   */
  drogon::Task<Response> JoinGame(Request request, std::string game_id);

  /**
   * @brief Читает партию из кеша, обращаясь к PostgreSQL при промахе или ошибке.
   * @param[in] game_id UUID партии из маршрута.
   * @return Задача с JSON-ответом: 200 с состоянием партии, 404 для неверного
   * или отсутствующего UUID, 503 при ошибке чтения БД.
   * @note Чтение не требует токена. Успешный ответ содержит X-Cache:
   * HIT, MISS или BYPASS. Ошибка Redis не препятствует чтению из PostgreSQL.
   */
  drogon::Task<Response> GetGame(std::string game_id);

  /**
   * @brief Передаёт состояние партии с чатом по одной строке JSON каждые три секунды.
   * @param[in] game_id UUID партии.
   * @param[in] snapshot Первый успешный ответ GetGame.
   * @param[in] stream Поток HTTP-ответа.
   * @param[in] connection Слабая ссылка для проверки соединения перед чтением.
   * @return Фоновая задача до конца партии, разрыва связи или истечения пяти минут.
   */
  drogon::AsyncTask SendUpdates(std::string game_id, Response snapshot,
                                drogon::ResponseStreamPtr stream,
                                std::weak_ptr<trantor::TcpConnection> connection);

  /**
   * @brief Проверяет права и сохраняет допустимый ход с оптимистической проверкой версии.
   * @param[in] request Запрос с X-Player-Token и JSON-полями from/to — парами [row, col].
   * @param[in] game_id UUID партии из маршрута.
   * @return Задача с JSON-ответом: 200 с новой позицией; 400 при неверном теле,
   * 401/403 при отсутствии или несовпадении токена, 404 для неизвестной партии,
   * 409 при конфликте состояния или очереди, 422 для недопустимого хода,
   * 503 при ошибке БД.
   * @note Запрос выполняет одно звено боя. Ход, версия партии и события
   * сохраняются атомарно; конкурентное изменение версии даёт 409.
   */
  drogon::Task<Response> MakeMove(Request request, std::string game_id);

  /**
   * @brief Проверяет права на сдачу или закрытие ожидающей партии и сохраняет результат.
   * @param[in] request Запрос с X-Player-Token и необязательным X-Request-Id.
   * @param[in] game_id UUID партии из маршрута.
   * @return Задача с JSON-ответом: 200 с завершённой партией, 401/403 при
   * ошибке авторизации, 404 для неверного или отсутствующего UUID,
   * 409 при повторном завершении или конфликте версии, 503 при ошибке БД.
   * @note В активной партии победа присуждается сопернику сдавшегося игрока;
   * ожидающая партия закрывается без победителя. Остаток цепочки боя очищается.
   */
  drogon::Task<Response> FinishGame(Request request, std::string game_id);

  /// @brief Сохраняет сообщение от имени участника незавершённой партии.
  drogon::Task<Response> PostMessage(Request request, std::string game_id);

  /// @brief Читает сообщения до указанного идентификатора или последние сообщения.
  drogon::Task<Response> GetMessages(Request request, std::string game_id);
  /// @brief Добавляет страницу чата в JSON. Возвращает false для неизвестной партии.
  drogon::Task<bool> LoadMessages(const std::string& game_id, Json::Value& body,
                                 std::int64_t before = 0);
  /// @brief Дополняет подтверждённую запись историей чата, сохраняя успех самой записи.
  drogon::Task<> AttachChat(Json::Value& state);

  /// @brief Возможные результаты попытки занять место чёрных.
  enum class JoinResult {
    kJoined,     ///< Второй игрок присоединился.
    kNotFound,   ///< Партия отсутствует.
    kNotWaiting  ///< Партия уже началась или закончилась.
  };

  /// @brief Сохраняет партию, ключ белых и событие. При потере прав возвращает nullopt.
  drogon::Task<std::optional<GameState>> InsertGame(
      const std::string& username, const std::string& token, const std::string& request_id);
  /// @brief Занимает сторону чёрных в партии game.id и заполняет состояние после входа.
  drogon::Task<JoinResult> AddOpponent(GameState& game, const std::string& username,
                                       const std::string& token, const std::string& request_id);
  /// @brief Читает доску и последние сообщения в одном снимке PostgreSQL.
  drogon::Task<bool> LoadSnapshot(const std::string& game_id, Json::Value& body);
  /// @brief Загружает состояние из PostgreSQL. Возвращает false для неизвестного UUID.
  drogon::Task<bool> LoadGame(const std::string& game_id, GameState& game);
  /// @brief Считает первую десятку по числу побед в партиях разных пользователей.
  drogon::Task<Json::Value> LoadLeaderboard();
  /// @brief Записывает позицию, ход и события. Возвращает номер хода или nullopt при конфликте.
  drogon::Task<std::optional<int>> SaveMove(const GameState& game, Side mover, Move move,
                                             bool promoted, const std::string& request_id);
  /// @brief Завершает партию. Возвращает новую версию или nullopt при конфликте.
  drogon::Task<std::optional<int>> SaveFinish(const GameState& game, const std::string& request_id);

  /**
   * @brief Определяет сторону игрока по секретному токену; при отсутствии возвращает nullopt.
   * @param[in] game_id Проверенный UUID партии.
   * @param[in] username Имя пользователя, полученное при проверке ключа учётной записи.
   * @param[in] token Исходный секретный токен из заголовка запроса.
   * @return Задача со стороной игрока либо std::nullopt, если соответствие не найдено.
   * @throws drogon::orm::DrogonDbException Если запрос к PostgreSQL не выполнен.
   * @note Сопоставление выполняется по SHA-256 токена, а не по открытому секрету.
   */
  drogon::Task<std::optional<Side>> FindPlayer(const std::string& game_id,
                                               const std::string& username,
                                               const std::string& token);

  /**
   * @brief Удаляет партию из кеша, допуская недоступность Redis.
   * @param[in] game_id Нормализованный UUID партии для ключа game:{id}.
   * @return Задача без значения, завершённая после попытки удаления.
   * @note Без клиента Redis сразу завершается. Ошибки удаления журналируются;
   * запись в PostgreSQL не откатывается, старая запись кеша ограничена TTL.
   */
  drogon::Task<> InvalidateCache(const std::string& game_id);

  drogon::orm::DbClientPtr db_; ///< Основное хранилище партий и событий outbox.
  drogon::nosql::RedisClientPtr redis_; ///< Необязательный клиент кеша.
  int cache_ttl_seconds_; ///< Время жизни записи кеша в секундах.
  std::atomic<std::uint64_t> games_created_{0}; ///< Созданные партии.
  std::atomic<std::uint64_t> moves_{0}; ///< Ходы, сохранённые в PostgreSQL.
  std::atomic<std::uint64_t> redis_reads_{0}; ///< Чтения партии из кеша.
  std::atomic<std::uint64_t> postgres_reads_{0}; ///< Чтения партии из PostgreSQL.
};

}  // namespace mini_checkers
