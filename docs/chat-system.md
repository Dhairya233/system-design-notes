# Design: real-time chat

## 1. What it must do
- One-to-one and group chats, messages delivered in order, delivered when the receiver comes back online.
- Online status, delivery receipts.
- Low latency while both people are online.

## 2. Estimates (assumptions)
| Item | Assumption | Result |
|---|---|---|
| Users online at once | 1 million | 1 million open connections |
| Messages | each online user sends 1 per minute | 1e6 / 60 ≈ **16,700 messages/s** |
| Connections per gateway server | about 50,000 (memory and file descriptors, not CPU) | at least **20 servers**, plan for 30 to survive failures |
| Message size | about 200 bytes | ingest about **3.3 MB/s** |
| Storage | 16,700 x 86,400 s x 200 B | about **290 GB/day** if that rate lasted all day, so tens of TB per year even at a fraction of it |

## 3. Architecture
```mermaid
flowchart LR
    C1[Client A] <-- WebSocket --> G1[Gateway 1]
    C2[Client B] <-- WebSocket --> G2[Gateway 2]
    G1 --> CH[Chat service]
    CH --> K[(Message log / queue)]
    CH --> S[(Message store, partitioned by conversation)]
    CH --> P[(Presence: user to gateway map)]
    K --> G2
    CH --> N[Push notification service]
```

```mermaid
sequenceDiagram
    participant A as Client A
    participant G1 as Gateway 1
    participant S as Chat service
    participant P as Presence store
    participant G2 as Gateway 2
    participant B as Client B
    A->>G1: message (client message id)
    G1->>S: forward
    S->>S: assign conversation sequence number
    S->>S: store (idempotent by message id)
    S-->>A: ack (sent)
    S->>P: which gateway holds B?
    alt B is online
        P-->>S: Gateway 2
        S->>G2: deliver
        G2->>B: message
        B-->>S: ack (delivered)
    else B is offline
        P-->>S: not connected
        S->>S: queue push notification
        Note over B,S: on reconnect, B asks for messages after its last sequence number
    end
```

**Send:** client A sends over its WebSocket. The chat service gives the message a per-conversation sequence number, stores it, then looks up which gateway holds B's connection and forwards it there. If B is offline, it goes to the push service and B fetches missed messages (everything after B's last seen sequence number) on reconnect.

## 4. Key decisions and why
| Decision | Choice | Why |
|---|---|---|
| Transport | WebSocket (see `network-protocols-python` for the framing details of a raw TCP version) | Server can push at any time; polling wastes bandwidth. |
| Ordering | Sequence number per conversation, assigned by one owner of that conversation | Global ordering is unnecessary and expensive. Clocks on phones cannot be trusted. |
| Storage key | Partition by conversation id, sort by sequence number | The common read is "latest N messages of one chat", which becomes one partition scan. |
| Delivery guarantee | At-least-once with client-side de-duplication by message id | Exactly-once over a network is not achievable; retries plus idempotent handling are. |
| Finding the gateway | Presence store maps user to gateway; use consistent hashing (see `sdlab/consistent_hash.py`) to spread users so adding a gateway moves few of them | Plain modulo hashing would reconnect almost everyone on every scale change. |
| Large groups | Fan out on read for very large groups, on write for small ones | Writing one message into 100,000 inboxes is wasteful. |
| Security | TLS everywhere, authenticate on connect, rate limit per user | Optionally end-to-end encryption, which means the server can no longer search messages. |

## 5. Failure modes
- **Gateway crashes:** its 50,000 clients reconnect (use jittered back-off so they do not all return in one second) and fetch missed messages by sequence number.
- **Network switch on a phone:** same recovery path, so the reconnect-and-catch-up path must be the main path, not an edge case.
- **Message store partition down:** messages queue in the log and are written when it recovers; senders see "sending" instead of "sent".
- **A client that stops reading** (a dead phone that still holds a connection) must not slow the others down: give every connection its own bounded outbox and drop it when the outbox fills. `network-protocols-python` implements exactly this and tests it.

## 6. Security
| Risk | Defence |
|---|---|
| Impersonation | Authenticate on connect (token checked by the gateway), never trust a user id sent inside a message |
| Eavesdropping | TLS on every hop; optional end-to-end encryption (then the server stores only ciphertext) |
| Message flooding | Rate limit per user (a token bucket, see `sdlab/rate_limiter.py`) and cap message size |
| Slow or silent clients holding resources | Join timeout, bounded outbox, connection limit per gateway |
| Spoofed output (names or text with control characters) | Validate display names, strip control characters from text before it reaches a terminal or log |
| Replay and duplicates | Message ids make retries idempotent |

## 7. What in this repository is real code
`network-protocols-python` has a working multi-client chat server over TCP with message framing, and `sdlab/consistent_hash.py` and `sdlab/rate_limiter.py` implement two pieces used above.
