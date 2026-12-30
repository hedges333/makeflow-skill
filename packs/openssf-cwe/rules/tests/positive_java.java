// Positive Semgrep fixture triggering OpenSSF / CWE Top 25 Java rules.
import java.io.File;
import java.io.InputStream;
import java.io.ObjectInputStream;
import java.net.URL;
import java.security.MessageDigest;
import java.sql.Statement;

@CrossOrigin(origins = "*")
public class PositiveJava {
  public void vulnerable(HttpRequest req, Statement stmt, InputStream raw) throws Exception {
    String user = req.getParameter("user");
    Runtime.getRuntime().exec("sh -c " + user);
    stmt.executeQuery("SELECT * FROM users WHERE name = '" + user + "'");
    File target = new File("/srv/files", req.getParameter("name"));
    Object obj = new ObjectInputStream(raw).readObject();
    new URL(req.getParameter("hook")).openConnection();
    MessageDigest md = MessageDigest.getInstance("MD5");
    Object verifier = NoopHostnameVerifier.INSTANCE;
    System.out.println(target.getName() + obj + md + verifier);
  }
}
