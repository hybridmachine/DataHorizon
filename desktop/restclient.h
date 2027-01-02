// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include <QJsonObject>
#include <QNetworkAccessManager>
#include <QObject>
#include <QPointer>
#include <functional>

class QNetworkReply;
class QSaveFile;

/**
 * @brief Authenticated HTTP/JSON client for the DataHorizon localhost REST service.
 * @ingroup desktop_core
 *
 * All desktop network traffic uses direct loopback connections (`QNetworkProxy::NoProxy`)
 * with bearer-token authentication, redirect rejection, and bounded inactivity timeouts.
 * Streaming upload and download methods verify byte counts and SHA-256 checksums without
 * buffering whole workbooks or exports in memory.
 */
class RestClient : public QObject {
    Q_OBJECT
public:
    /// Callback invoked with the decoded JSON response body and an error string (empty on success).
    using Callback = std::function<void(QJsonObject, QString)>;
    /// Progress callback receiving `(bytesTransferred, totalBytes)`.
    using Progress = std::function<void(qint64, qint64)>;
    /// Transfers abort after this many milliseconds without any byte moving either way.
    static constexpr int TransferInactivityMs = 60000;
    explicit RestClient(QObject *parent = nullptr);
    /// Configures the base service URL and bearer token, advancing generation().
    void configure(const QString &url, const QString &token);
    /**
     * @brief Sends an authenticated JSON request to @p path.
     *
     * @param path Relative API endpoint path (e.g. `"/v1/workbooks"`).
     * @param body JSON request payload (ignored when @p post is `false`).
     * @param callback Invoked asynchronously with the decoded JSON reply and error text.
     * @param post `true` for HTTP POST, `false` for HTTP GET.
     * @param timeoutMs Inactivity timeout in milliseconds; long operations (such as a large
     *                  apply) pass a longer value than the 15-second default.
     */
    QPointer<QNetworkReply> request(const QString &path, const QJsonObject &body, Callback callback, bool post = true, int timeoutMs = 15000);
    /**
     * @brief Like request(), but drops the reply when @p owner no longer exists.
     *
     * request() runs its callback for as long as this client lives. A dialog can be closed before the
     * reply arrives, so whatever a callback captures by pointer or reference must live as long as @p owner.
     */
    QPointer<QNetworkReply> requestFor(QObject *owner, const QString &path, const QJsonObject &body, Callback callback, bool post = true, int timeoutMs = 15000);
    /**
     * @brief Like requestFor(), for something that the window keeps showing until it is read again.
     *
     * A read that fails because the service or the file is busy is repeated a few times, with longer pauses, while
     * @p wanted returns true. The callback gets the answer or the last error.
     */
    void readFor(QObject *owner, const QString &path, const QJsonObject &body, const std::function<bool()> &wanted, const Callback &callback, int pauseMs = 250);
    /// Resolve a UI wait once, reporting SERVICE_CHANGED if configure() invalidates the reply.
    /// Durable mutations still require operation ID reconciliation.
    void requestInSession(const QString &path, const QJsonObject &body, const Callback &callback, bool post = true, int timeoutMs = 15000);
    /**
     * @brief Streams @p filePath to `PUT /v1/uploads/{id}` without reading it into memory.
     *
     * The callback receives the service's receipt, already checked against the bytes and
     * SHA-256 that were read from the file. The returned reply can be passed to cancel();
     * the callback then reports a cancelled transfer.
     */
    QPointer<QNetworkReply> upload(const QString &id, const QString &filePath, Callback callback, const Progress &progress = {});
    /**
     * @brief Streams `GET /v1/exports/{exportId}` into an open @p destination as it arrives.
     *
     * The callback receives `{bytes, sha256}` of what was written after checking the count
     * against `Content-Length`; the caller compares them with the export job's result before
     * committing the destination.
     */
    QPointer<QNetworkReply> download(const QString &exportId, QSaveFile *destination, Callback callback, const Progress &progress = {});
    /**
     * @brief Aborts an upload or download started by this client.
     *
     * Its callback runs with `{"code":"CANCELLED"}` and a cancelled error message.
     */
    static void cancel(QNetworkReply *reply);
    /// Returns the currently configured service base URL.
    QString url() const { return m_url; }
    /// Monotonically incremented each time configure() changes the active service session.
    quint64 generation() const { return m_generation; }
    /// Validates a terminal operation receipt against @p operation (and committed status if @p committedOnly).
    static bool validReceipt(const QJsonObject &receipt, const QString &operation, bool committedOnly = false);
signals:
    /// Emitted whenever configure() binds the client to a service endpoint.
    void configured();
private:
    QNetworkRequest prepared(const QString &path, int timeoutMs) const;
    static QString errorFrom(QNetworkReply *reply, const QByteArray &body, QJsonObject &object);
    QNetworkAccessManager m_network;
    QString m_url, m_token;
    quint64 m_generation = 0;
};
