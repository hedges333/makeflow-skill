// Negative Semgrep fixture demonstrating clean secure C# patterns.
using System;
using System.Diagnostics;
using System.Security.Cryptography;
using System.Text.Json;

public class NegativeCSharp {
  public void Safe(SqlConnection conn, string jsonText, CorsPolicyBuilder policy) {
    var psi = new ProcessStartInfo { FileName = "git", UseShellExecute = false };
    psi.ArgumentList.Add("--version");
    var cmd = new SqlCommand("SELECT * FROM Users WHERE Name = @name", conn);
    var obj = JsonSerializer.Deserialize<object>(jsonText);
    var hash = SHA256.Create();
    policy.WithOrigins("https://app.example.com");
    Console.WriteLine($"{cmd}{obj}{hash}");
  }
}
