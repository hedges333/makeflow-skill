// Negative Semgrep fixture demonstrating clean secure Java patterns.
import java.security.MessageDigest;
import java.sql.Connection;
import java.sql.PreparedStatement;

@CrossOrigin(origins = "https://app.example.com")
public class NegativeJava {
  public void safe(Connection conn, String user) throws Exception {
    ProcessBuilder pb = new ProcessBuilder("git", "--version");
    PreparedStatement ps = conn.prepareStatement("SELECT * FROM users WHERE name = ?");
    ps.setString(1, user);
    MessageDigest md = MessageDigest.getInstance("SHA-256");
    System.out.println(pb.command() + md.getAlgorithm());
  }
}
