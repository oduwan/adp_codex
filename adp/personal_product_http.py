"""Same personal credentials, supervisor and stop fence, explicitly selected."""
from .personal_network import PersonalDiscoveryRead, PersonalGitHubTransport, validate_forge_page
from .personal_product_child import validate_product
from .network_http import NetworkTransportError
from .discovery_github import GitHubDiscoveryAdapter, Response
from types import SimpleNamespace
import re
from .runtime_limits import request_allowance


class PersonalProductTransport(PersonalGitHubTransport):
    validator = staticmethod(validate_product)
    http_child = "personal_product_child.py"

    def request(self, method, path, body, *, seconds):
        response = super().request(method, path, body, seconds=seconds)
        native = Response(response.status, None, self.last_response[2])
        parser = GitHubDiscoveryAdapter(self.target.owner + "/" + self.target.name,
            SimpleNamespace(get=lambda _: native), max_requests=1)
        parser._halt, parser._requests = False, 0
        checked = parser._get(path, observe_transport=False)
        if checked.status == 0 or checked.status == 200 and parser._halt:
            raise NetworkTransportError("UNKNOWN: native control headers or rate budget unavailable")
        if method == "GET" and response.status == 200 and re.fullmatch(
                re.escape(self.target.api) + r"/(?:pulls(?:/[1-9][0-9]*/reviews)?|issues/[1-9][0-9]*/comments)\?(?:state=all&(?:head=[A-Za-z0-9_.%~-]+&)?)?per_page=100&page=[1-9][0-9]*", path):
            validate_forge_page(path, response, checked.headers)
        return response


class PersonalProjectRead(PersonalDiscoveryRead):
    def get(self, path, *, seconds=None):
        seconds = self.service.limits.request_timeout_seconds if seconds is None else request_allowance(seconds)
        # One shared operation budget. Only this request's allowance is shorter;
        # every persistent profile/M2/count tightening stays on the same object.
        return super().get(path, seconds=seconds)
