package com.google.gson.functional;



import static org.junit.jupiter.api.Assertions.*;
import com.google.gson.Gson;
import com.google.gson.JsonParseException;
import com.google.gson.JsonPrimitive;
import com.google.gson.JsonSyntaxException;
import com.google.gson.ToNumberPolicy;
import com.google.gson.ToNumberStrategy;
import com.google.gson.TypeAdapter;
import com.google.gson.internal.LazilyParsedNumber;
import com.google.gson.stream.JsonReader;
import com.google.gson.stream.JsonToken;
import com.google.gson.stream.MalformedJsonException;
import java.io.IOException;
import java.io.ObjectOutputStream;
import java.io.OutputStream;
import java.io.StringReader;
import java.math.BigDecimal;
import java.math.BigInteger;
import org.junit.jupiter.api.Test;

public class NumberLimitsTest {
  private static final int MAX_LENGTH = 10_000;

  private static JsonReader jsonReader(String json) {
    return new JsonReader(new StringReader(json));
  }

  /**
   * Tests how {@link JsonReader} behaves for large numbers.
   *
   * <p>Currently {@link JsonReader} itself does not enforce any limits. The reasons for this are:
   *
   * <ul>
   *   <li>Methods such as {@link JsonReader#nextDouble()} seem to have no problem parsing extremely
   *       large or small numbers (it rounds to 0 or Infinity) (to be verified?; if it had
   *       performance problems with certain numbers, then it would affect other parts of Gson which
   *       parse as float or double as well)
   *   <li>Enforcing limits only when a JSON number is encountered would be ineffective when users
   *       want to consume a JSON number as string using {@link JsonReader#nextString()} unless they
   *       explicitly call {@link JsonReader#peek()} and check if the value is a JSON number.
   *       Otherwise the limits could be circumvented because {@link JsonReader#nextString()} reads
   *       both strings and numbers, and for JSON strings no restrictions are enforced.
   * </ul>
   */
  @Test
  public void testJsonReader() throws IOException {
    JsonReader reader = jsonReader("1".repeat(1000));
    assertEquals(JsonToken.NUMBER, reader.peek());
    assertEquals("1".repeat(1000), reader.nextString());

    JsonReader reader2 = jsonReader("1".repeat(MAX_LENGTH + 1));
    // Currently JsonReader does not recognize large JSON numbers as numbers but treats them
    // as unquoted string
    MalformedJsonException e = assertThrows(MalformedJsonException.class, () -> reader2.peek());
    assertTrue(e.getMessage().startsWith("Use JsonReader.setStrictness(Strictness.LENIENT) to accept malformed JSON"));

    reader = jsonReader("1e9999");
    assertEquals(JsonToken.NUMBER, reader.peek());
    assertEquals("1e9999", reader.nextString());

    reader = jsonReader("1e+9999");
    assertEquals(JsonToken.NUMBER, reader.peek());
    assertEquals("1e+9999", reader.nextString());

    reader = jsonReader("1e10000");
    assertEquals(JsonToken.NUMBER, reader.peek());
    assertEquals("1e10000", reader.nextString());

    reader = jsonReader("1e00001");
    assertEquals(JsonToken.NUMBER, reader.peek());
    assertEquals("1e00001", reader.nextString());
  }

  @Test
  public void testJsonPrimitive() {
    assertEquals(new BigDecimal("1".repeat(MAX_LENGTH)), new JsonPrimitive("1".repeat(MAX_LENGTH)).getAsBigDecimal());
    assertEquals(new BigDecimal("1e9999"), new JsonPrimitive("1e9999").getAsBigDecimal());
    assertEquals(new BigDecimal("1e-9999"), new JsonPrimitive("1e-9999").getAsBigDecimal());

    // BigInteger to BigDecimal does not enforce limits
    assertEquals(new BigDecimal("1".repeat(MAX_LENGTH + 10)), new JsonPrimitive(new BigInteger("1".repeat(MAX_LENGTH + 10))).getAsBigDecimal());

    // BigInteger to BigInteger and BigDecimal to BigDecimal are not restricted by limits
    BigInteger bigInteger = new BigInteger("1".repeat(MAX_LENGTH + 10));
    assertSame(bigInteger, new JsonPrimitive(bigInteger).getAsBigInteger());
    BigDecimal bigDecimal = new BigDecimal("1".repeat(MAX_LENGTH + 10));
    assertSame(bigDecimal, new JsonPrimitive(bigDecimal).getAsBigDecimal());
    bigDecimal = new BigDecimal("1e100000");
    assertSame(bigDecimal, new JsonPrimitive(bigDecimal).getAsBigDecimal());

    JsonPrimitive number1 = new JsonPrimitive("1".repeat(MAX_LENGTH + 1));
    NumberFormatException e =
        assertThrows(NumberFormatException.class, () -> number1.getAsBigDecimal());
    assertEquals("Number string too large: 111111111111111111111111111111...", e.getMessage());

    JsonPrimitive number2 = new JsonPrimitive("1e10000");
    e = assertThrows(NumberFormatException.class, () -> number2.getAsBigDecimal());
    assertEquals("Number has unsupported scale: 1e10000", e.getMessage());

    JsonPrimitive number3 = new JsonPrimitive("1e-10000");
    e = assertThrows(NumberFormatException.class, () -> number3.getAsBigDecimal());
    assertEquals("Number has unsupported scale: 1e-10000", e.getMessage());

    assertEquals(new BigInteger("1".repeat(MAX_LENGTH)), new JsonPrimitive("1".repeat(MAX_LENGTH)).getAsBigInteger());

    JsonPrimitive number4 = new JsonPrimitive("1".repeat(MAX_LENGTH + 1));
    e = assertThrows(NumberFormatException.class, () -> number4.getAsBigInteger());
    assertEquals("Number string too large: 111111111111111111111111111111...", e.getMessage());

    // These are actually rejected because `JsonPrimitive#getAsBigInteger()` requires `scale == 0`
    JsonPrimitive number5 = new JsonPrimitive(new BigDecimal("1e10000"));
    e = assertThrows(NumberFormatException.class, () -> number5.getAsBigInteger());
    assertEquals("Invalid BigInteger: 1E+10000", e.getMessage());

    JsonPrimitive number6 = new JsonPrimitive(new BigDecimal("1e-10000"));
    e = assertThrows(NumberFormatException.class, () -> number6.getAsBigInteger());
    assertEquals("Invalid BigInteger: 1E-10000", e.getMessage());
  }

  @Test
  public void testToNumberPolicy() throws IOException {
    ToNumberStrategy strategy = ToNumberPolicy.BIG_DECIMAL;

    assertEquals(new BigDecimal("1".repeat(MAX_LENGTH)), strategy.readNumber(jsonReader("\"" + "1".repeat(MAX_LENGTH) + "\"")));
    assertEquals(new BigDecimal("1e9999"), strategy.readNumber(jsonReader("1e9999")));

    JsonReader jsonReader1 = jsonReader("\"" + "1".repeat(MAX_LENGTH + 1) + "\"");
    JsonParseException e =
        assertThrows(JsonParseException.class, () -> strategy.readNumber(jsonReader1));
    assertEquals("Cannot parse " + "1".repeat(MAX_LENGTH + 1) + "; at path $", e.getMessage());
    assertEquals("Number string too large: 111111111111111111111111111111...", e.getCause().getMessage());

    JsonReader jsonReader2 = jsonReader("\"1e10000\"");
    e = assertThrows(JsonParseException.class, () -> strategy.readNumber(jsonReader2));
    assertEquals("Cannot parse 1e10000; at path $", e.getMessage());
    assertEquals("Number has unsupported scale: 1e10000", e.getCause().getMessage());
  }

  @Test
  public void testLazilyParsedNumber() throws IOException {
    assertEquals(new BigDecimal("1".repeat(MAX_LENGTH)).intValue(), new LazilyParsedNumber("1".repeat(MAX_LENGTH)).intValue());
    assertEquals(new BigDecimal("1e9999").intValue(), new LazilyParsedNumber("1e9999").intValue());

    LazilyParsedNumber number1 = new LazilyParsedNumber("1".repeat(MAX_LENGTH + 1));
    NumberFormatException e = assertThrows(NumberFormatException.class, () -> number1.intValue());
    assertEquals("Number string too large: 111111111111111111111111111111...", e.getMessage());

    LazilyParsedNumber number2 = new LazilyParsedNumber("1e10000");
    e = assertThrows(NumberFormatException.class, () -> number2.intValue());
    assertEquals("Number has unsupported scale: 1e10000", e.getMessage());

    LazilyParsedNumber number3 = new LazilyParsedNumber("1e10000");
    e = assertThrows(NumberFormatException.class, () -> number3.longValue());
    assertEquals("Number has unsupported scale: 1e10000", e.getMessage());

    ObjectOutputStream objOut = new ObjectOutputStream(OutputStream.nullOutputStream());
    // Number is serialized as BigDecimal; should also enforce limits during this conversion
    e =
        assertThrows(
            NumberFormatException.class,
            () -> objOut.writeObject(new LazilyParsedNumber("1e10000")));
    assertEquals("Number has unsupported scale: 1e10000", e.getMessage());
  }

  @Test
  public void testBigDecimalAdapter() throws IOException {
    TypeAdapter<BigDecimal> adapter = new Gson().getAdapter(BigDecimal.class);

    assertEquals(new BigDecimal("1".repeat(MAX_LENGTH)), adapter.fromJson("\"" + "1".repeat(MAX_LENGTH) + "\""));
    assertEquals(new BigDecimal("1e9999"), adapter.fromJson("\"1e9999\""));

    String json = "\"" + "1".repeat(MAX_LENGTH + 1) + "\"";
    JsonSyntaxException e = assertThrows(JsonSyntaxException.class, () -> adapter.fromJson(json));
    assertEquals("Failed parsing '" + "1".repeat(MAX_LENGTH + 1) + "' as BigDecimal; at path $", e.getMessage());
    assertEquals("Number string too large: 111111111111111111111111111111...", e.getCause().getMessage());

    e = assertThrows(JsonSyntaxException.class, () -> adapter.fromJson("\"1e10000\""));
    assertEquals("Failed parsing '1e10000' as BigDecimal; at path $", e.getMessage());
    assertEquals("Number has unsupported scale: 1e10000", e.getCause().getMessage());
  }

  @Test
  public void testBigIntegerAdapter() throws IOException {
    TypeAdapter<BigInteger> adapter = new Gson().getAdapter(BigInteger.class);

    assertEquals(new BigInteger("1".repeat(MAX_LENGTH)), adapter.fromJson("\"" + "1".repeat(MAX_LENGTH) + "\""));

    String json = "\"" + "1".repeat(MAX_LENGTH + 1) + "\"";
    JsonSyntaxException e = assertThrows(JsonSyntaxException.class, () -> adapter.fromJson(json));
    assertEquals("Failed parsing '" + "1".repeat(MAX_LENGTH + 1) + "' as BigInteger; at path $", e.getMessage());
    assertEquals("Number string too large: 111111111111111111111111111111...", e.getCause().getMessage());
  }
}
