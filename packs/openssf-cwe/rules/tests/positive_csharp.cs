// Positive Semgrep fixture triggering OpenSSF / CWE Top 25 C# rules.
using System;
using System.Diagnostics;
using System.IO;
using System.Net.Http;
using System.Runtime.Serialization.Formatters.Binary;
using System.Security.Cryptography;

public class PositiveCSharp {
  public void Vulnerable(SqlConnection conn, Stream stream, HttpClient client, CorsPolicyBuilder policy, HttpClientHandler handler) {
    var psi = new ProcessStartInfo { FileName = "cmd.exe", UseShellExecute = true };
    var cmd = new SqlCommand("SELECT * FROM Users WHERE Name = '" + Request.Query["name"] + "'", conn);
    var text = File.ReadAllText(Path.Combine("/srv/files", Request.Query["file"]));
    var obj = new BinaryFormatter().Deserialize(stream);
    var resp = client.GetAsync(Request.Query["url"]);
    var hash = MD5.Create();
    handler.ServerCertificateCustomValidationCallback = (m, c, ch, e) => true;
    policy.AllowAnyOrigin();
    Console.WriteLine($"{psi}{cmd}{text}{obj}{resp}{hash}");
  }
}
