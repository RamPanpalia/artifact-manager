param(
    [Parameter(Mandatory)][string]$SocketPath,
    [Parameter(Mandatory)][string]$ThreadId
)
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)

Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Net.Http;
using System.Net.Sockets;
using System.Net.WebSockets;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

public sealed class ArtifactCodexConnection : IDisposable {
    private readonly ClientWebSocket socket = new ClientWebSocket();
    private readonly HttpMessageInvoker invoker;

    public ArtifactCodexConnection(string path) {
        var handler = new SocketsHttpHandler {
            UseProxy = false,
            ConnectCallback = async (_, token) => {
                var transport = new Socket(AddressFamily.Unix, SocketType.Stream, ProtocolType.Unspecified);
                try {
                    await transport.ConnectAsync(new UnixDomainSocketEndPoint(path), token);
                    return new NetworkStream(transport, ownsSocket: true);
                } catch {
                    transport.Dispose();
                    throw;
                }
            }
        };
        invoker = new HttpMessageInvoker(handler);
        try {
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(8));
            socket.ConnectAsync(new Uri("ws://localhost/rpc"), invoker, timeout.Token).GetAwaiter().GetResult();
        } catch {
            Dispose();
            throw;
        }
    }

    public string Request(string message, int id) {
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(8));
        Send(message, timeout.Token);
        while (true) {
            var response = Read(timeout.Token);
            using var json = JsonDocument.Parse(response);
            if (json.RootElement.TryGetProperty("id", out var responseId)
                && responseId.ValueKind == JsonValueKind.Number && responseId.GetInt32() == id)
                return response;
        }
    }

    public void Notify(string message) {
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(8));
        Send(message, timeout.Token);
    }

    private void Send(string message, CancellationToken token) =>
        socket.SendAsync(new ArraySegment<byte>(Encoding.UTF8.GetBytes(message)),
                         WebSocketMessageType.Text, true, token).GetAwaiter().GetResult();

    private string Read(CancellationToken token) {
        using var data = new MemoryStream();
        byte[] buffer = new byte[4096];
        WebSocketReceiveResult frame;
        do {
            frame = socket.ReceiveAsync(new ArraySegment<byte>(buffer), token).GetAwaiter().GetResult();
            if (frame.MessageType == WebSocketMessageType.Close) throw new IOException("Codex closed the connection.");
            data.Write(buffer, 0, frame.Count);
        } while (!frame.EndOfMessage);
        return Encoding.UTF8.GetString(data.ToArray());
    }

    public void Dispose() {
        socket.Dispose();
        invoker.Dispose();
    }
}
'@

function Invoke-CodexRpc($connection, [int]$id, [string]$method, [hashtable]$parameters) {
    $wire = @{ id = $id; method = $method; params = $parameters } | ConvertTo-Json -Depth 8 -Compress
    $response = $connection.Request($wire, $id) | ConvertFrom-Json
    if ($response.error) { throw "$method failed: $($response.error.message)" }
    $response.result
}

$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
$connection = [ArtifactCodexConnection]::new($SocketPath)
try {
    $null = Invoke-CodexRpc $connection 1 'initialize' @{
        clientInfo = @{ name = 'artifact_manager'; version = '0.1.0' }
    }
    $connection.Notify('{"method":"initialized"}')
    $result = Invoke-CodexRpc $connection 2 'thread/read' @{ threadId = $ThreadId; includeTurns = $false }
    if ($result.thread.id -ne $ThreadId -or $result.thread.status.type -notin @('active', 'idle')) {
        throw 'Open the selected conversation on this Codex App Server before watching it.'
    }
    if (!$request.prompt) {
        Write-Output 'ready'
    } elseif ($result.thread.status.type -eq 'active') {
        Write-Output 'busy'
    } else {
        $started = Invoke-CodexRpc $connection 3 'turn/start' @{
            threadId = $ThreadId
            input = @(@{ type = 'text'; text = $request.prompt })
        }
        if (!$started.turn.id) { throw 'Codex did not confirm the turn.' }
        Write-Output 'delivered'
    }
} finally {
    $connection.Dispose()
}
