"""Check the distributed Qt TLS plugin without using the development plugins."""

import argparse
import json
from pathlib import Path
import sys


def check(application: Path, probe_openai: bool = False) -> dict[str, object]:
    bindings = application.resolve() / 'Contents/Frameworks/PyQt6'
    plugins = bindings / 'Qt6/plugins'
    backend = plugins / 'tls/libqsecuretransportbackend.dylib'
    if not backend.is_file():
        raise RuntimeError('Distributed macOS TLS plugin is missing')
    if 'PyQt6.QtCore' in sys.modules:
        raise RuntimeError('Run the distribution check in a fresh Python process')
    import PyQt6
    # Load both the bindings and the plugin from the same application. Mixing
    # development Qt frameworks with a relocated plugin loads Qt twice.
    PyQt6.__path__ = [str(bindings)]
    from PyQt6.QtCore import QCoreApplication, QTimer, QUrl
    app = QCoreApplication([])
    # Replace the search path entirely, so a developer installation cannot hide
    # missing plugins in the application shipped to users. Run in a fresh process.
    QCoreApplication.setLibraryPaths([str(plugins)])
    from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkRequest, QSslSocket
    if 'securetransport' not in QSslSocket.availableBackends() or not QSslSocket.supportsSsl():
        raise RuntimeError('Distributed Qt TLS plugin cannot be loaded')
    result: dict[str, object] = {'distributed_tls': True, 'backend': QSslSocket.activeBackend()}
    if probe_openai:
        network = QNetworkAccessManager()
        request = QNetworkRequest(QUrl('https://api.openai.com/v1/models'))
        request.setTransferTimeout(15000)
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        # No API key, OAuth token or roast data is used by this transport check.
        reply = network.get(request)
        timeout = QTimer()
        timeout.setSingleShot(True)
        timeout.timeout.connect(reply.abort)
        reply.finished.connect(app.quit)
        timeout.start(20000)
        app.exec()
        timeout.stop()
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        encrypted = reply.attribute(QNetworkRequest.Attribute.ConnectionEncryptedAttribute)
        if not encrypted or status is None:
            raise RuntimeError(f'Distributed HTTPS probe failed (network error {reply.error().value})')
        result.update(openai_https=True, http_status=int(status))
        reply.deleteLater()
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('application', type=Path)
    parser.add_argument('--probe-openai', action='store_true')
    options = parser.parse_args()
    print(json.dumps(check(options.application, options.probe_openai)))
