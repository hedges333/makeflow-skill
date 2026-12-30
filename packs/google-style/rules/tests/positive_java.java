import java.io.InputStream;
import java.io.ObjectInputStream;
import java.lang.reflect.Field;

public class PositiveJavaSample {
  public static int sharedCounter = 0;

  public Object loadObject(InputStream in) throws Exception {
    ObjectInputStream stream = new ObjectInputStream(in);
    return stream.readObject();
  }

  public void unlockField(Field field) throws Exception {
    field.setAccessible(true);
    Class.forName("com.example.Plugin");
  }
}
