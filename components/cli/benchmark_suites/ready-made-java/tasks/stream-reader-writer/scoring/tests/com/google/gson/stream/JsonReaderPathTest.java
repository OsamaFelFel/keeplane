/*
 * Copyright (C) 2014 Google Inc.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

package com.google.gson.stream;

import static org.junit.jupiter.api.Assertions.*;

import com.google.gson.JsonElement;
import com.google.gson.Strictness;
import com.google.gson.internal.JsonReaderInternalAccess;
import com.google.gson.internal.Streams;
import com.google.gson.internal.bind.JsonTreeReader;
import java.io.IOException;
import java.io.StringReader;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.EnumSource;

@SuppressWarnings("resource")
public class JsonReaderPathTest {
  @ParameterizedTest
  @EnumSource(Factory.class)
  public void path(Factory factory) throws IOException {
    JsonReader reader = factory.create("{\"a\":[2,true,false,null,\"b\",{\"c\":\"d\"},[3]]}");
    assertEquals("$", reader.getPreviousPath());
    assertEquals("$", reader.getPath());
    reader.beginObject();
    assertEquals("$.", reader.getPreviousPath());
    assertEquals("$.", reader.getPath());
    String unused1 = reader.nextName();
    assertEquals("$.a", reader.getPreviousPath());
    assertEquals("$.a", reader.getPath());
    reader.beginArray();
    assertEquals("$.a[0]", reader.getPreviousPath());
    assertEquals("$.a[0]", reader.getPath());
    int unused2 = reader.nextInt();
    assertEquals("$.a[0]", reader.getPreviousPath());
    assertEquals("$.a[1]", reader.getPath());
    boolean unused3 = reader.nextBoolean();
    assertEquals("$.a[1]", reader.getPreviousPath());
    assertEquals("$.a[2]", reader.getPath());
    boolean unused4 = reader.nextBoolean();
    assertEquals("$.a[2]", reader.getPreviousPath());
    assertEquals("$.a[3]", reader.getPath());
    reader.nextNull();
    assertEquals("$.a[3]", reader.getPreviousPath());
    assertEquals("$.a[4]", reader.getPath());
    String unused5 = reader.nextString();
    assertEquals("$.a[4]", reader.getPreviousPath());
    assertEquals("$.a[5]", reader.getPath());
    reader.beginObject();
    assertEquals("$.a[5].", reader.getPreviousPath());
    assertEquals("$.a[5].", reader.getPath());
    String unused6 = reader.nextName();
    assertEquals("$.a[5].c", reader.getPreviousPath());
    assertEquals("$.a[5].c", reader.getPath());
    String unused7 = reader.nextString();
    assertEquals("$.a[5].c", reader.getPreviousPath());
    assertEquals("$.a[5].c", reader.getPath());
    reader.endObject();
    assertEquals("$.a[5]", reader.getPreviousPath());
    assertEquals("$.a[6]", reader.getPath());
    reader.beginArray();
    assertEquals("$.a[6][0]", reader.getPreviousPath());
    assertEquals("$.a[6][0]", reader.getPath());
    int unused8 = reader.nextInt();
    assertEquals("$.a[6][0]", reader.getPreviousPath());
    assertEquals("$.a[6][1]", reader.getPath());
    reader.endArray();
    assertEquals("$.a[6]", reader.getPreviousPath());
    assertEquals("$.a[7]", reader.getPath());
    reader.endArray();
    assertEquals("$.a", reader.getPreviousPath());
    assertEquals("$.a", reader.getPath());
    reader.endObject();
    assertEquals("$", reader.getPreviousPath());
    assertEquals("$", reader.getPath());
  }

  @ParameterizedTest
  @EnumSource(Factory.class)
  public void objectPath(Factory factory) throws IOException {
    JsonReader reader = factory.create("{\"a\":1,\"b\":2}");
    assertEquals("$", reader.getPreviousPath());
    assertEquals("$", reader.getPath());

    JsonToken unused1 = reader.peek();
    assertEquals("$", reader.getPreviousPath());
    assertEquals("$", reader.getPath());
    reader.beginObject();
    assertEquals("$.", reader.getPreviousPath());
    assertEquals("$.", reader.getPath());

    JsonToken unused2 = reader.peek();
    assertEquals("$.", reader.getPreviousPath());
    assertEquals("$.", reader.getPath());
    String unused3 = reader.nextName();
    assertEquals("$.a", reader.getPreviousPath());
    assertEquals("$.a", reader.getPath());

    JsonToken unused4 = reader.peek();
    assertEquals("$.a", reader.getPreviousPath());
    assertEquals("$.a", reader.getPath());
    int unused5 = reader.nextInt();
    assertEquals("$.a", reader.getPreviousPath());
    assertEquals("$.a", reader.getPath());

    JsonToken unused6 = reader.peek();
    assertEquals("$.a", reader.getPreviousPath());
    assertEquals("$.a", reader.getPath());
    String unused7 = reader.nextName();
    assertEquals("$.b", reader.getPreviousPath());
    assertEquals("$.b", reader.getPath());

    JsonToken unused8 = reader.peek();
    assertEquals("$.b", reader.getPreviousPath());
    assertEquals("$.b", reader.getPath());
    int unused9 = reader.nextInt();
    assertEquals("$.b", reader.getPreviousPath());
    assertEquals("$.b", reader.getPath());

    JsonToken unused10 = reader.peek();
    assertEquals("$.b", reader.getPreviousPath());
    assertEquals("$.b", reader.getPath());
    reader.endObject();
    assertEquals("$", reader.getPreviousPath());
    assertEquals("$", reader.getPath());

    JsonToken unused11 = reader.peek();
    assertEquals("$", reader.getPreviousPath());
    assertEquals("$", reader.getPath());
    reader.close();
    assertEquals("$", reader.getPreviousPath());
    assertEquals("$", reader.getPath());
  }

  @ParameterizedTest
  @EnumSource(Factory.class)
  public void arrayPath(Factory factory) throws IOException {
    JsonReader reader = factory.create("[1,2]");
    assertEquals("$", reader.getPreviousPath());
    assertEquals("$", reader.getPath());

    JsonToken unused1 = reader.peek();
    assertEquals("$", reader.getPreviousPath());
    assertEquals("$", reader.getPath());
    reader.beginArray();
    assertEquals("$[0]", reader.getPreviousPath());
    assertEquals("$[0]", reader.getPath());

    JsonToken unused2 = reader.peek();
    assertEquals("$[0]", reader.getPreviousPath());
    assertEquals("$[0]", reader.getPath());
    int unused3 = reader.nextInt();
    assertEquals("$[0]", reader.getPreviousPath());
    assertEquals("$[1]", reader.getPath());

    JsonToken unused4 = reader.peek();
    assertEquals("$[0]", reader.getPreviousPath());
    assertEquals("$[1]", reader.getPath());
    int unused5 = reader.nextInt();
    assertEquals("$[1]", reader.getPreviousPath());
    assertEquals("$[2]", reader.getPath());

    JsonToken unused6 = reader.peek();
    assertEquals("$[1]", reader.getPreviousPath());
    assertEquals("$[2]", reader.getPath());
    reader.endArray();
    assertEquals("$", reader.getPreviousPath());
    assertEquals("$", reader.getPath());

    JsonToken unused7 = reader.peek();
    assertEquals("$", reader.getPreviousPath());
    assertEquals("$", reader.getPath());
    reader.close();
    assertEquals("$", reader.getPreviousPath());
    assertEquals("$", reader.getPath());
  }

  @ParameterizedTest
  @EnumSource(Factory.class)
  public void multipleTopLevelValuesInOneDocument(Factory factory) throws IOException {
    if (factory != Factory.STRING_READER) {
      return;
    }

    JsonReader reader = factory.create("[][]");
    reader.setStrictness(Strictness.LENIENT);

    reader.beginArray();
    reader.endArray();
    assertEquals("$", reader.getPreviousPath());
    assertEquals("$", reader.getPath());
    reader.beginArray();
    reader.endArray();
    assertEquals("$", reader.getPreviousPath());
    assertEquals("$", reader.getPath());
  }

  @ParameterizedTest
  @EnumSource(Factory.class)
  public void skipArrayElements(Factory factory) throws IOException {
    JsonReader reader = factory.create("[1,2,3]");
    reader.beginArray();
    reader.skipValue();
    reader.skipValue();
    assertEquals("$[1]", reader.getPreviousPath());
    assertEquals("$[2]", reader.getPath());
  }

  @ParameterizedTest
  @EnumSource(Factory.class)
  public void skipArrayEnd(Factory factory) throws IOException {
    JsonReader reader = factory.create("[[],1]");
    reader.beginArray();
    reader.beginArray();
    assertEquals("$[0][0]", reader.getPreviousPath());
    assertEquals("$[0][0]", reader.getPath());
    reader.skipValue(); // skip end of array
    assertEquals("$[0]", reader.getPreviousPath());
    assertEquals("$[1]", reader.getPath());
  }

  @ParameterizedTest
  @EnumSource(Factory.class)
  public void skipObjectNames(Factory factory) throws IOException {
    JsonReader reader = factory.create("{\"a\":[]}");
    reader.beginObject();
    reader.skipValue();
    assertEquals("$.<skipped>", reader.getPreviousPath());
    assertEquals("$.<skipped>", reader.getPath());

    reader.beginArray();
    assertEquals("$.<skipped>[0]", reader.getPreviousPath());
    assertEquals("$.<skipped>[0]", reader.getPath());
  }

  @ParameterizedTest
  @EnumSource(Factory.class)
  public void skipObjectValues(Factory factory) throws IOException {
    JsonReader reader = factory.create("{\"a\":1,\"b\":2}");
    reader.beginObject();
    assertEquals("$.", reader.getPreviousPath());
    assertEquals("$.", reader.getPath());
    String unused1 = reader.nextName();
    reader.skipValue();
    assertEquals("$.a", reader.getPreviousPath());
    assertEquals("$.a", reader.getPath());
    String unused2 = reader.nextName();
    assertEquals("$.b", reader.getPreviousPath());
    assertEquals("$.b", reader.getPath());
  }

  @ParameterizedTest
  @EnumSource(Factory.class)
  public void skipObjectEnd(Factory factory) throws IOException {
    JsonReader reader = factory.create("{\"a\":{},\"b\":2}");
    reader.beginObject();
    String unused = reader.nextName();
    reader.beginObject();
    assertEquals("$.a.", reader.getPreviousPath());
    assertEquals("$.a.", reader.getPath());
    reader.skipValue(); // skip end of object
    assertEquals("$.a", reader.getPreviousPath());
    assertEquals("$.a", reader.getPath());
  }

  @ParameterizedTest
  @EnumSource(Factory.class)
  public void skipNestedStructures(Factory factory) throws IOException {
    JsonReader reader = factory.create("[[1,2,3],4]");
    reader.beginArray();
    reader.skipValue();
    assertEquals("$[0]", reader.getPreviousPath());
    assertEquals("$[1]", reader.getPath());
  }

  @ParameterizedTest
  @EnumSource(Factory.class)
  public void skipEndOfDocument(Factory factory) throws IOException {
    JsonReader reader = factory.create("[]");
    reader.beginArray();
    reader.endArray();
    assertEquals("$", reader.getPreviousPath());
    assertEquals("$", reader.getPath());
    reader.skipValue();
    assertEquals("$", reader.getPreviousPath());
    assertEquals("$", reader.getPath());
    reader.skipValue();
    assertEquals("$", reader.getPreviousPath());
    assertEquals("$", reader.getPath());
  }

  @ParameterizedTest
  @EnumSource(Factory.class)
  public void arrayOfObjects(Factory factory) throws IOException {
    JsonReader reader = factory.create("[{},{},{}]");
    reader.beginArray();
    assertEquals("$[0]", reader.getPreviousPath());
    assertEquals("$[0]", reader.getPath());
    reader.beginObject();
    assertEquals("$[0].", reader.getPreviousPath());
    assertEquals("$[0].", reader.getPath());
    reader.endObject();
    assertEquals("$[0]", reader.getPreviousPath());
    assertEquals("$[1]", reader.getPath());
    reader.beginObject();
    assertEquals("$[1].", reader.getPreviousPath());
    assertEquals("$[1].", reader.getPath());
    reader.endObject();
    assertEquals("$[1]", reader.getPreviousPath());
    assertEquals("$[2]", reader.getPath());
    reader.beginObject();
    assertEquals("$[2].", reader.getPreviousPath());
    assertEquals("$[2].", reader.getPath());
    reader.endObject();
    assertEquals("$[2]", reader.getPreviousPath());
    assertEquals("$[3]", reader.getPath());
    reader.endArray();
    assertEquals("$", reader.getPreviousPath());
    assertEquals("$", reader.getPath());
  }

  @ParameterizedTest
  @EnumSource(Factory.class)
  public void arrayOfArrays(Factory factory) throws IOException {
    JsonReader reader = factory.create("[[],[],[]]");
    reader.beginArray();
    assertEquals("$[0]", reader.getPreviousPath());
    assertEquals("$[0]", reader.getPath());
    reader.beginArray();
    assertEquals("$[0][0]", reader.getPreviousPath());
    assertEquals("$[0][0]", reader.getPath());
    reader.endArray();
    assertEquals("$[0]", reader.getPreviousPath());
    assertEquals("$[1]", reader.getPath());
    reader.beginArray();
    assertEquals("$[1][0]", reader.getPreviousPath());
    assertEquals("$[1][0]", reader.getPath());
    reader.endArray();
    assertEquals("$[1]", reader.getPreviousPath());
    assertEquals("$[2]", reader.getPath());
    reader.beginArray();
    assertEquals("$[2][0]", reader.getPreviousPath());
    assertEquals("$[2][0]", reader.getPath());
    reader.endArray();
    assertEquals("$[2]", reader.getPreviousPath());
    assertEquals("$[3]", reader.getPath());
    reader.endArray();
    assertEquals("$", reader.getPreviousPath());
    assertEquals("$", reader.getPath());
  }

  @ParameterizedTest
  @EnumSource(Factory.class)
  public void objectOfObjects(Factory factory) throws IOException {
    JsonReader reader = factory.create("{\"a\":{\"a1\":1,\"a2\":2},\"b\":{\"b1\":1}}");
    reader.beginObject();
    assertEquals("$.", reader.getPreviousPath());
    assertEquals("$.", reader.getPath());
    String unused1 = reader.nextName();
    assertEquals("$.a", reader.getPreviousPath());
    assertEquals("$.a", reader.getPath());
    reader.beginObject();
    assertEquals("$.a.", reader.getPreviousPath());
    assertEquals("$.a.", reader.getPath());
    String unused2 = reader.nextName();
    assertEquals("$.a.a1", reader.getPreviousPath());
    assertEquals("$.a.a1", reader.getPath());
    int unused3 = reader.nextInt();
    assertEquals("$.a.a1", reader.getPreviousPath());
    assertEquals("$.a.a1", reader.getPath());
    String unused4 = reader.nextName();
    assertEquals("$.a.a2", reader.getPreviousPath());
    assertEquals("$.a.a2", reader.getPath());
    int unused5 = reader.nextInt();
    assertEquals("$.a.a2", reader.getPreviousPath());
    assertEquals("$.a.a2", reader.getPath());
    reader.endObject();
    assertEquals("$.a", reader.getPreviousPath());
    assertEquals("$.a", reader.getPath());
    String unused6 = reader.nextName();
    assertEquals("$.b", reader.getPreviousPath());
    assertEquals("$.b", reader.getPath());
    reader.beginObject();
    assertEquals("$.b.", reader.getPreviousPath());
    assertEquals("$.b.", reader.getPath());
    String unused7 = reader.nextName();
    assertEquals("$.b.b1", reader.getPreviousPath());
    assertEquals("$.b.b1", reader.getPath());
    int unused8 = reader.nextInt();
    assertEquals("$.b.b1", reader.getPreviousPath());
    assertEquals("$.b.b1", reader.getPath());
    reader.endObject();
    assertEquals("$.b", reader.getPreviousPath());
    assertEquals("$.b", reader.getPath());
    reader.endObject();
    assertEquals("$", reader.getPreviousPath());
    assertEquals("$", reader.getPath());
  }

  @ParameterizedTest
  @EnumSource(Factory.class)
  public void promoteNameToValueUpdatesPath(Factory factory) throws IOException {
    JsonReader reader = factory.create("{\"name\":\"value\"}");
    reader.beginObject();
    JsonReaderInternalAccess.INSTANCE.promoteNameToValue(reader);
    String s1 = reader.nextString();
    assertEquals("name", s1);
    assertEquals("$.name", reader.getPreviousPath());
    assertEquals("$.name", reader.getPath());
    String s2 = reader.nextString();
    assertEquals("value", s2);
    assertEquals("$.name", reader.getPreviousPath());
    assertEquals("$.name", reader.getPath());
    reader.endObject();
  }

  @ParameterizedTest
  @EnumSource(Factory.class)
  public void promoteNameToValueUpdatesPath_skip(Factory factory) throws IOException {
    JsonReader reader = factory.create("{\"name\":\"value\"}");
    reader.beginObject();
    JsonReaderInternalAccess.INSTANCE.promoteNameToValue(reader);
    reader.skipValue();
    // Slight behavior difference, but probably acceptable; trying to fix this in JsonTreeReader
    // would make its implementation unnecessarily complex
    String expectedPath = factory == Factory.STRING_READER ? "$.<skipped>" : "$.name";
    assertEquals(expectedPath, reader.getPreviousPath());
    assertEquals(expectedPath, reader.getPath());
    String s = reader.nextString();
    assertEquals("value", s);
    assertEquals(expectedPath, reader.getPreviousPath());
    assertEquals(expectedPath, reader.getPath());
    reader.endObject();
  }

  @ParameterizedTest
  @EnumSource(Factory.class)
  public void promoteNameToValueUpdatesPath_number(Factory factory) throws IOException {
    JsonReader reader = factory.create("{\"1\":\"value\"}");
    reader.beginObject();
    JsonReaderInternalAccess.INSTANCE.promoteNameToValue(reader);
    long number = reader.nextLong();
    assertEquals(1, number);
    assertEquals("$.1", reader.getPreviousPath());
    assertEquals("$.1", reader.getPath());
    String s = reader.nextString();
    assertEquals("value", s);
    assertEquals("$.1", reader.getPreviousPath());
    assertEquals("$.1", reader.getPath());
    reader.endObject();
  }

  @ParameterizedTest
  @EnumSource(Factory.class)
  public void promoteNameToValueUpdatesPath_unquotedNumber(Factory factory) throws IOException {
    if (factory != Factory.STRING_READER) {
      return;
    }

    // JSON object with unquoted name 1; should be promoted to unquoted string, not to JSON number
    JsonReader reader = factory.create("{1: \"value\"}");
    reader.setStrictness(Strictness.LENIENT);

    reader.beginObject();
    JsonReaderInternalAccess.INSTANCE.promoteNameToValue(reader);
    assertEquals(JsonToken.STRING, reader.peek());
    long number = reader.nextLong();
    assertEquals(1, number);
    assertEquals("$.1", reader.getPreviousPath());
    assertEquals("$.1", reader.getPath());
    String s = reader.nextString();
    assertEquals("value", s);
    assertEquals("$.1", reader.getPreviousPath());
    assertEquals("$.1", reader.getPath());
    reader.endObject();
  }

  public enum Factory {
    STRING_READER {
      @Override
      public JsonReader create(String data) {
        return new JsonReader(new StringReader(data));
      }
    },
    OBJECT_READER {
      @Override
      public JsonReader create(String data) {
        JsonElement element = Streams.parse(new JsonReader(new StringReader(data)));
        return new JsonTreeReader(element);
      }
    };

    abstract JsonReader create(String data);
  }
}
