"""Response shapes. Every value returned by the client is a plain ``dict``;
these TypedDicts describe the documented keys for editors and type checkers.
The API may add keys at any time."""

from typing import Any, Dict, List, Literal, Optional, TypedDict

ServerStatus = Literal[
    "PROVISIONING",
    "ACTIVE",
    "STOPPED",
    "SUSPENDED",
    "ARCHIVED",
    "DESTROYING",
    "DESTROYED",
    "ERROR",
]

BackupStatus = Literal["PENDING", "AVAILABLE", "EXPIRED", "ERROR"]

BillingCycle = Literal["monthly", "monthly-prepaid"]
TrafficCapAction = Literal["throttle", "stop"]


class User(TypedDict, total=False):
    id: str
    email: str
    balance: str


class Billing(TypedDict, total=False):
    balance: str
    hourlySpend: str


class Nat(TypedDict, total=False):
    """NoctHost Cloud server without a public IPv4: ``ssh -p <sshPort> root@<ipv4>``."""

    ipv4: str
    host: str
    sshPort: int
    portStart: int
    portCount: int


class TrafficCap(TypedDict, total=False):
    gb: int
    action: TrafficCapAction
    reached: bool


class ServerApp(TypedDict, total=False):
    slug: str
    name: str


class Server(TypedDict, total=False):
    id: str
    label: str
    status: ServerStatus
    outage: Any
    provider: str
    region: str
    plan: str
    image: str
    appSlug: Optional[str]
    app: Optional[Dict[str, Any]]
    ipv4: Optional[str]
    ipv6: Optional[str]
    nat: Optional[Nat]
    hourlyPrice: str
    accessType: Literal["ssh", "rdp"]
    reipInProgress: bool
    reinstallInProgress: bool
    failureReason: Optional[str]
    hasSavedCopy: bool
    recoveryKey: Optional[str]
    autoBackup: bool
    autoBackupHourly: str
    billingCycle: BillingCycle
    monthlyPrice: str
    paidUntil: Optional[str]
    autoRenew: bool
    tags: List[str]
    metadata: Optional[Dict[str, str]]
    trafficCap: Optional[TrafficCap]
    createdAt: str


class ServerPage(TypedDict, total=False):
    servers: List[Server]
    reipEnabled: bool
    nextCursor: Optional[str]


class Quote(TypedDict, total=False):
    providerId: str
    planId: str
    regionId: str
    billingCycle: str
    hourlyPrice: str
    monthlyPrice: str
    backupHourlyPrice: str
    firstChargeUsd: str
    trafficGb: Optional[float]
    publicIpv4: bool
    spendableUsd: str
    fleetHourlyAfter: str
    covers: bool
    refusal: Optional[str]
    refusalStatus: Optional[int]


class ConsoleLink(TypedDict, total=False):
    url: str
    expiresAt: str


class Bandwidth(TypedDict, total=False):
    usedGb: Optional[float]
    capGb: Optional[float]


class PublicIpv4Result(TypedDict, total=False):
    ipv4: str
    hourlyPrice: str


class DetachIpv4Result(TypedDict, total=False):
    ok: bool
    nat: Nat


class ReinstallResult(TypedDict, total=False):
    server: Server
    passwordSource: str


class Provider(TypedDict, total=False):
    id: str
    label: str
    available: bool


class ProvidersResponse(TypedDict, total=False):
    providers: List[Provider]
    outages: Dict[str, Dict[str, str]]


class RootPasswordResult(TypedDict, total=False):
    password: str
    matchesRequested: bool
    note: str


class Backup(TypedDict, total=False):
    id: str
    label: str
    status: BackupStatus
    region: str
    plan: str
    provider: str
    serverId: Optional[str]
    createdAt: str
    expiresAt: str


class OkResponse(TypedDict, total=False):
    ok: bool


class LoadBalancerBackend(TypedDict, total=False):
    serverId: str
    label: str
    ipv4: Optional[str]
    status: str


class ForwardingRule(TypedDict, total=False):
    frontendProtocol: Literal["HTTP", "HTTPS", "TCP"]
    frontendPort: int
    backendProtocol: Literal["HTTP", "HTTPS", "TCP"]
    backendPort: int


class LoadBalancer(TypedDict, total=False):
    id: str
    label: str
    status: str
    region: str
    ipv4: Optional[str]
    forwardingRules: List[ForwardingRule]
    balancingAlgorithm: Literal["roundrobin", "leastconn"]
    backends: List[LoadBalancerBackend]
    hourlyPrice: str
    createdAt: str


class Webhook(TypedDict, total=False):
    id: str
    url: str
    events: List[str]
    enabled: bool
    failureCount: int
    disabledAt: Optional[str]
    createdAt: str


class WebhookWithSecret(TypedDict, total=False):
    webhook: Webhook
    secret: str


class WebhookTestResult(TypedDict, total=False):
    ok: bool
    responseCode: Optional[int]
    error: Optional[str]
    delivery: Dict[str, Any]


class NoctHostPlans(TypedDict, total=False):
    label: str
    regions: List[Dict[str, Any]]
    plans: List[Dict[str, Any]]
    traffic: Dict[str, Any]
    portCount: int
    ipv6Notice: Optional[str]
    ipv4Available: bool
    ipv6Available: bool
