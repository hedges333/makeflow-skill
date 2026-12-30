import java.util.Collections;
import java.util.List;

public final class NegativeJavaSample {
  public static final int MAX_RETRIES = 3;
  public static final List<String> ALLOWED_MODES = Collections.singletonList("strict");

  public String formatStatus(String label) {
    return label == null ? "unknown" : label.trim();
  }
}
