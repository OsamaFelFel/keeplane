/*
 * Copyright (C) 2011 Google Inc.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

package com.google.gson;



import static org.junit.jupiter.api.Assertions.*;
import com.google.gson.common.MoreAsserts;
import java.math.BigDecimal;
import java.math.BigInteger;
import org.junit.jupiter.api.Test;

/**
 * Tests handling of JSON arrays.
 *
 * @author Jesse Wilson
 */
public final class JsonArrayTest {

  @Test
  public void testEqualsOnEmptyArray() {
    MoreAsserts.assertEqualsAndHashCode(new JsonArray(), new JsonArray());
  }

  @Test
  public void testEqualsNonEmptyArray() {
    JsonArray a = new JsonArray();
    JsonArray b = new JsonArray();

    assertEquals(a, a);

    a.add(new JsonObject());
    assertFalse(a.equals(b));
    assertFalse(b.equals(a));

    b.add(new JsonObject());
    MoreAsserts.assertEqualsAndHashCode(a, b);

    a.add(new JsonObject());
    assertFalse(a.equals(b));
    assertFalse(b.equals(a));

    b.add(JsonNull.INSTANCE);
    assertFalse(a.equals(b));
    assertFalse(b.equals(a));
  }

  @Test
  public void testRemove() {
    JsonArray array = new JsonArray();
    assertThrows(IndexOutOfBoundsException.class, () -> array.remove(0));

    JsonPrimitive a = new JsonPrimitive("a");
    array.add(a);
    assertTrue(array.remove(a));
    assertFalse(array.contains(a));
    array.add(a);
    array.add(new JsonPrimitive("b"));
    assertEquals("b", array.remove(1).getAsString());
    assertEquals(1, array.size());
    assertTrue(array.contains(a));
  }

  @Test
  public void testSet() {
    JsonArray array = new JsonArray();
    JsonPrimitive value = new JsonPrimitive(1);
    assertThrows(IndexOutOfBoundsException.class, () -> array.set(0, value));

    JsonPrimitive a = new JsonPrimitive("a");
    array.add(a);

    JsonPrimitive b = new JsonPrimitive("b");
    JsonElement oldValue = array.set(0, b);
    assertEquals(a, oldValue);
    assertEquals("b", array.get(0).getAsString());

    oldValue = array.set(0, null);
    assertEquals(b, oldValue);
    assertEquals(JsonNull.INSTANCE, array.get(0));

    oldValue = array.set(0, new JsonPrimitive("c"));
    assertEquals(JsonNull.INSTANCE, oldValue);
    assertEquals("c", array.get(0).getAsString());
    assertEquals(1, array.size());
  }

  @Test
  public void testDeepCopy() {
    JsonArray original = new JsonArray();
    JsonArray firstEntry = new JsonArray();
    original.add(firstEntry);

    JsonArray copy = original.deepCopy();
    original.add(new JsonPrimitive("y"));

    assertEquals(1, copy.size());
    firstEntry.add(new JsonPrimitive("z"));

    assertEquals(1, original.get(0).getAsJsonArray().size());
    assertEquals(0, copy.get(0).getAsJsonArray().size());
  }

  @Test
  public void testIsEmpty() {
    JsonArray array = new JsonArray();
    assertTrue(array.isEmpty());

    JsonPrimitive a = new JsonPrimitive("a");
    array.add(a);
    assertFalse(array.isEmpty());

    array.remove(0);
    assertTrue(array.isEmpty());
  }

  @Test
  public void testFailedGetArrayValues() {
    JsonArray jsonArray = new JsonArray();
    jsonArray.add(
        JsonParser.parseString(
            "{"
                + "\"key1\":\"value1\","
                + "\"key2\":\"value2\","
                + "\"key3\":\"value3\","
                + "\"key4\":\"value4\""
                + "}"));

    Exception e = assertThrows(UnsupportedOperationException.class, () -> jsonArray.getAsBoolean());
    assertEquals("JsonObject", e.getMessage());

    e = assertThrows(IndexOutOfBoundsException.class, () -> jsonArray.get(-1));
    assertEquals("Index -1 out of bounds for length 1", e.getMessage());

    e = assertThrows(UnsupportedOperationException.class, () -> jsonArray.getAsString());
    assertEquals("JsonObject", e.getMessage());

    jsonArray.remove(0);
    jsonArray.add("hello");
    e = assertThrows(NumberFormatException.class, () -> jsonArray.getAsDouble());
    assertEquals("For input string: \"hello\"", e.getMessage());

    e = assertThrows(NumberFormatException.class, () -> jsonArray.getAsInt());
    assertEquals("For input string: \"hello\"", e.getMessage());

    e = assertThrows(IllegalStateException.class, () -> jsonArray.get(0).getAsJsonArray());
    assertEquals("Not a JSON Array: \"hello\"", e.getMessage());

    e = assertThrows(IllegalStateException.class, () -> jsonArray.getAsJsonObject());
    assertEquals("Not a JSON Object: [\"hello\"]", e.getMessage());

    e = assertThrows(NumberFormatException.class, () -> jsonArray.getAsLong());
    assertEquals("For input string: \"hello\"", e.getMessage());
  }

  @Test
  public void testGetAs_WrongArraySize() {
    JsonArray jsonArray = new JsonArray();
    var e = assertThrows(IllegalStateException.class, () -> jsonArray.getAsByte());
    assertEquals("Array must have size 1, but has size 0", e.getMessage());

    jsonArray.add(true);
    jsonArray.add(false);
    e = assertThrows(IllegalStateException.class, () -> jsonArray.getAsByte());
    assertEquals("Array must have size 1, but has size 2", e.getMessage());
  }

  @Test
  public void testStringPrimitiveAddition() {
    JsonArray jsonArray = new JsonArray();

    jsonArray.add("Hello");
    jsonArray.add("Goodbye");
    jsonArray.add("Thank you");
    jsonArray.add((String) null);
    jsonArray.add("Yes");

    assertEquals("[\"Hello\",\"Goodbye\",\"Thank you\",null,\"Yes\"]", jsonArray.toString());
  }

  @Test
  public void testIntegerPrimitiveAddition() {
    JsonArray jsonArray = new JsonArray();

    int x = 1;
    jsonArray.add(x);

    x = 2;
    jsonArray.add(x);

    x = -3;
    jsonArray.add(x);

    jsonArray.add((Integer) null);

    x = 4;
    jsonArray.add(x);

    x = 0;
    jsonArray.add(x);

    assertEquals("[1,2,-3,null,4,0]", jsonArray.toString());
  }

  @Test
  public void testDoublePrimitiveAddition() {
    JsonArray jsonArray = new JsonArray();

    double x = 1.0;
    jsonArray.add(x);

    x = 2.13232;
    jsonArray.add(x);

    x = 0.121;
    jsonArray.add(x);

    jsonArray.add((Double) null);

    x = -0.00234;
    jsonArray.add(x);

    jsonArray.add((Double) null);

    assertEquals("[1.0,2.13232,0.121,null,-0.00234,null]", jsonArray.toString());
  }

  @Test
  public void testBooleanPrimitiveAddition() {
    JsonArray jsonArray = new JsonArray();

    jsonArray.add(true);
    jsonArray.add(true);
    jsonArray.add(false);
    jsonArray.add(false);
    jsonArray.add((Boolean) null);
    jsonArray.add(true);

    assertEquals("[true,true,false,false,null,true]", jsonArray.toString());
  }

  @Test
  public void testCharPrimitiveAddition() {
    JsonArray jsonArray = new JsonArray();

    jsonArray.add('a');
    jsonArray.add('e');
    jsonArray.add('i');
    jsonArray.add((char) 111);
    jsonArray.add((Character) null);
    jsonArray.add('u');
    jsonArray.add("and sometimes Y");

    assertEquals("[\"a\",\"e\",\"i\",\"o\",null,\"u\",\"and sometimes Y\"]", jsonArray.toString());
  }

  @Test
  public void testMixedPrimitiveAddition() {
    JsonArray jsonArray = new JsonArray();

    jsonArray.add('a');
    jsonArray.add("apple");
    jsonArray.add(12121);
    jsonArray.add((char) 111);

    jsonArray.add((Boolean) null);
    assertEquals(JsonNull.INSTANCE, jsonArray.get(jsonArray.size() - 1));

    jsonArray.add((Character) null);
    assertEquals(JsonNull.INSTANCE, jsonArray.get(jsonArray.size() - 1));

    jsonArray.add(12.232);
    jsonArray.add(BigInteger.valueOf(2323));

    assertEquals("[\"a\",\"apple\",12121,\"o\",null,null,12.232,2323]", jsonArray.toString());
  }

  @Test
  public void testNullPrimitiveAddition() {
    JsonArray jsonArray = new JsonArray();

    jsonArray.add((Character) null);
    jsonArray.add((Boolean) null);
    jsonArray.add((Integer) null);
    jsonArray.add((Double) null);
    jsonArray.add((Float) null);
    jsonArray.add((BigInteger) null);
    jsonArray.add((String) null);
    jsonArray.add((Boolean) null);
    jsonArray.add((Number) null);

    assertEquals("[null,null,null,null,null,null,null,null,null]", jsonArray.toString());
    for (int i = 0; i < jsonArray.size(); i++) {
      // Verify that they are actually a JsonNull and not a Java null
      assertEquals(JsonNull.INSTANCE, jsonArray.get(i));
    }
  }

  @Test
  public void testNullJsonElementAddition() {
    JsonArray jsonArray = new JsonArray();
    jsonArray.add((JsonElement) null);
    assertEquals(JsonNull.INSTANCE, jsonArray.get(0));
  }

  @Test
  public void testSameAddition() {
    JsonArray jsonArray = new JsonArray();

    jsonArray.add('a');
    jsonArray.add('a');
    jsonArray.add(true);
    jsonArray.add(true);
    jsonArray.add(1212);
    jsonArray.add(1212);
    jsonArray.add(34.34);
    jsonArray.add(34.34);
    jsonArray.add((Boolean) null);
    jsonArray.add((Boolean) null);

    assertEquals("[\"a\",\"a\",true,true,1212,1212,34.34,34.34,null,null]", jsonArray.toString());
  }

  @Test
  public void testToString() {
    JsonArray array = new JsonArray();
    assertEquals("[]", array.toString());

    array.add(JsonNull.INSTANCE);
    array.add(Float.NaN);
    array.add("a\0");
    JsonArray nestedArray = new JsonArray();
    nestedArray.add('"');
    array.add(nestedArray);
    JsonObject nestedObject = new JsonObject();
    nestedObject.addProperty("n\0", 1);
    array.add(nestedObject);
    assertEquals("[null,NaN,\"a\\u0000\",[\"\\\"\"],{\"n\\u0000\":1}]", array.toString());
  }

  @Test
  public void testAddNullElement() {
    JsonArray jsonArray = new JsonArray();
    JsonElement element = null;
    jsonArray.add(element);
    assertEquals(JsonNull.INSTANCE, jsonArray.get(0));
  }

  @Test
  public void testAddAll() {
    // set up Arrays
    JsonArray jsonArrayToAdd = new JsonArray();
    JsonArray jsonArray = new JsonArray();

    // initialize variables to add
    Number number = 1;
    String string = "test";
    double d = 10.10;
    BigDecimal bigDecimal = new BigDecimal("215.87");
    BigInteger bigInteger = new BigInteger("215");
    float f = 10.4f;
    long l = 12345678910L;
    int i = 10;
    byte b = 10;
    char c = 'a';
    short s = 10;
    boolean bool = true;

    // add variables to Array
    jsonArrayToAdd.add(number);
    jsonArrayToAdd.add(string);
    jsonArrayToAdd.add(d);
    jsonArrayToAdd.add(bigDecimal);
    jsonArrayToAdd.add(bigInteger);
    jsonArrayToAdd.add(f);
    jsonArrayToAdd.add(l);
    jsonArrayToAdd.add(i);
    jsonArrayToAdd.add(b);
    jsonArrayToAdd.add(c);
    jsonArrayToAdd.add(s);
    jsonArrayToAdd.add(bool);

    // execute method
    jsonArray.addAll(jsonArrayToAdd);

    // check
    assertEquals(jsonArrayToAdd, jsonArray);
  }

  @Test
  public void testGetSingleElementAsNumber() {
    JsonArray singleElement = new JsonArray();
    Number number = 1;
    singleElement.add(number);
    assertEquals(number, singleElement.getAsNumber());
  }

  @Test
  public void testGetElementsAsNumberException() {
    JsonArray singleElement = new JsonArray();
    Number number = 1;
    singleElement.add(number);
    singleElement.add(number);
    assertThrows(IllegalStateException.class, () -> singleElement.getAsNumber());
  }

  @Test
  public void testGetSingleElementAsString() {
    JsonArray singleElement = new JsonArray();
    String string = "test";
    singleElement.add(string);
    assertEquals(string, singleElement.getAsString());
  }

  @Test
  public void testGetElementsAsStringException() {
    JsonArray singleElement = new JsonArray();
    String string = "test";
    singleElement.add(string);
    singleElement.add(string);
    assertThrows(IllegalStateException.class, () -> singleElement.getAsString());
  }

  @Test
  public void testGetSingleElementAsDouble() {
    JsonArray singleElement = new JsonArray();
    double d = 10.10;
    singleElement.add(d);
    assertEquals(d, singleElement.getAsDouble());
  }

  @Test
  public void testGetElementsAsDoubleException() {
    JsonArray singleElement = new JsonArray();
    double d = 10.10;
    singleElement.add(d);
    singleElement.add(d);
    assertThrows(IllegalStateException.class, () -> singleElement.getAsDouble());
  }

  @Test
  public void testGetSingleElementAsBigDecimal() {
    JsonArray singleElement = new JsonArray();
    BigDecimal bigDecimal = new BigDecimal("215.87");
    singleElement.add(bigDecimal);
    assertEquals(bigDecimal, singleElement.getAsBigDecimal());
  }

  @Test
  public void testGetElementsAsBigDecimalException() {
    JsonArray singleElement = new JsonArray();
    BigDecimal bigDecimal = new BigDecimal("215.87");
    singleElement.add(bigDecimal);
    singleElement.add(bigDecimal);
    assertThrows(IllegalStateException.class, () -> singleElement.getAsBigDecimal());
  }

  @Test
  public void testGetSingleElementAsBigInteger() {
    JsonArray singleElement = new JsonArray();
    BigInteger bigInteger = new BigInteger("215");
    singleElement.add(bigInteger);
    assertEquals(bigInteger, singleElement.getAsBigInteger());
  }

  @Test
  public void testGetElementsAsBigIntegerException() {
    JsonArray singleElement = new JsonArray();
    BigInteger bigInteger = new BigInteger("215");
    singleElement.add(bigInteger);
    singleElement.add(bigInteger);
    assertThrows(IllegalStateException.class, () -> singleElement.getAsBigInteger());
  }

  @Test
  public void testGetSingleElementAsFloat() {
    JsonArray singleElement = new JsonArray();
    float f = 10.4f;
    singleElement.add(f);
    assertEquals(f, singleElement.getAsFloat());
  }

  @Test
  public void testGetElementsAsFloatException() {
    JsonArray singleElement = new JsonArray();
    float f = 10.4f;
    singleElement.add(f);
    singleElement.add(f);
    assertThrows(IllegalStateException.class, () -> singleElement.getAsFloat());
  }

  @Test
  public void testGetSingleElementAsLong() {
    JsonArray singleElement = new JsonArray();
    long l = 12345678910L;
    singleElement.add(l);
    assertEquals(l, singleElement.getAsLong());
  }

  @Test
  public void testGetElementsAsLongException() {
    JsonArray singleElement = new JsonArray();
    long l = 12345678910L;
    singleElement.add(l);
    singleElement.add(l);
    assertThrows(IllegalStateException.class, () -> singleElement.getAsLong());
  }

  @Test
  public void testGetSingleElementAsInt() {
    JsonArray singleElement = new JsonArray();
    int i = 10;
    singleElement.add(i);
    assertEquals(i, singleElement.getAsInt());
  }

  @Test
  public void testGetElementsAsIntException() {
    JsonArray singleElement = new JsonArray();
    int i = 10;
    singleElement.add(i);
    singleElement.add(i);
    assertThrows(IllegalStateException.class, () -> singleElement.getAsInt());
  }

  @Test
  public void testGetSingleElementAsByte() {
    JsonArray singleElement = new JsonArray();
    byte b = 10;
    singleElement.add(b);
    assertEquals(b, singleElement.getAsByte());
  }

  @Test
  public void testGetElementsAsByteException() {
    JsonArray singleElement = new JsonArray();
    byte b = 10;
    singleElement.add(b);
    singleElement.add(b);
    assertThrows(IllegalStateException.class, () -> singleElement.getAsByte());
  }

  @Test
  @SuppressWarnings("deprecation") // for JsonArray.getAsCharacter()
  public void testGetSingleElementAsCharacter() {
    JsonArray singleElement = new JsonArray();
    char c = 'a';
    singleElement.add(c);
    assertEquals(c, singleElement.getAsCharacter());
  }

  @Test
  @SuppressWarnings("deprecation") // for JsonArray.getAsCharacter()
  public void testGetElementsAsCharacterException() {
    JsonArray singleElement = new JsonArray();
    char c = 'a';
    singleElement.add(c);
    singleElement.add(c);
    assertThrows(IllegalStateException.class, () -> singleElement.getAsCharacter());
  }

  @Test
  public void testGetSingleElementAsShort() {
    JsonArray singleElement = new JsonArray();
    short s = 10;
    singleElement.add(s);
    assertEquals(s, singleElement.getAsShort());
  }

  @Test
  public void testGetElementsAsShortException() {
    JsonArray singleElement = new JsonArray();
    short s = 10;
    singleElement.add(s);
    singleElement.add(s);
    assertThrows(IllegalStateException.class, () -> singleElement.getAsShort());
  }

  @Test
  public void testGetSingleElementAsBoolean() {
    JsonArray singleElement = new JsonArray();
    boolean bool = true;
    singleElement.add(bool);
    assertEquals(bool, singleElement.getAsBoolean());
  }

  @Test
  public void testGetElementsAsBooleanException() {
    JsonArray singleElement = new JsonArray();
    boolean bool = true;
    singleElement.add(bool);
    singleElement.add(bool);
    assertThrows(IllegalStateException.class, () -> singleElement.getAsBoolean());
  }
}
