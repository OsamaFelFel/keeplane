/*
 * Copyright (C) 2008 Google Inc.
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
package com.google.gson.functional;



import static org.junit.jupiter.api.Assertions.*;
import com.google.gson.FieldNamingPolicy;
import com.google.gson.FieldNamingStrategy;
import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.annotations.SerializedName;
import com.google.gson.common.TestTypes.ClassWithSerializedNameFields;
import com.google.gson.common.TestTypes.StringWrapper;
import java.lang.reflect.Field;
import java.util.List;
import java.util.Locale;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

/**
 * Functional tests for naming policies.
 *
 * @author Inderjeet Singh
 * @author Joel Leitch
 */
public class NamingPolicyTest {
  private GsonBuilder builder;

  @BeforeEach
  public void setUp() throws Exception {
    builder = new GsonBuilder();
  }

  @Test
  public void testGsonWithNonDefaultFieldNamingPolicySerialization() {
    Gson gson = builder.setFieldNamingPolicy(FieldNamingPolicy.UPPER_CAMEL_CASE).create();
    StringWrapper target = new StringWrapper("blah");
    assertEquals("{\"SomeConstantStringInstanceField\":\""
                + target.someConstantStringInstanceField
                + "\"}", gson.toJson(target));
  }

  @Test
  public void testGsonWithNonDefaultFieldNamingPolicyDeserialization() {
    Gson gson = builder.setFieldNamingPolicy(FieldNamingPolicy.UPPER_CAMEL_CASE).create();
    String target = "{\"SomeConstantStringInstanceField\":\"someValue\"}";
    StringWrapper deserializedObject = gson.fromJson(target, StringWrapper.class);
    assertEquals("someValue", deserializedObject.someConstantStringInstanceField);
  }

  @Test
  public void testGsonWithLowerCaseDashPolicySerialization() {
    Gson gson = builder.setFieldNamingPolicy(FieldNamingPolicy.LOWER_CASE_WITH_DASHES).create();
    StringWrapper target = new StringWrapper("blah");
    assertEquals("{\"some-constant-string-instance-field\":\""
                + target.someConstantStringInstanceField
                + "\"}", gson.toJson(target));
  }

  @Test
  public void testGsonWithLowerCaseDotPolicySerialization() {
    Gson gson = builder.setFieldNamingPolicy(FieldNamingPolicy.LOWER_CASE_WITH_DOTS).create();
    StringWrapper target = new StringWrapper("blah");
    assertEquals("{\"some.constant.string.instance.field\":\""
                + target.someConstantStringInstanceField
                + "\"}", gson.toJson(target));
  }

  @Test
  public void testGsonWithLowerCaseDotPolicyDeserialization() {
    Gson gson = builder.setFieldNamingPolicy(FieldNamingPolicy.LOWER_CASE_WITH_DOTS).create();
    String target = "{\"some.constant.string.instance.field\":\"someValue\"}";
    StringWrapper deserializedObject = gson.fromJson(target, StringWrapper.class);
    assertEquals("someValue", deserializedObject.someConstantStringInstanceField);
  }

  @Test
  public void testGsonWithLowerCaseDashPolicyDeserialization() {
    Gson gson = builder.setFieldNamingPolicy(FieldNamingPolicy.LOWER_CASE_WITH_DASHES).create();
    String target = "{\"some-constant-string-instance-field\":\"someValue\"}";
    StringWrapper deserializedObject = gson.fromJson(target, StringWrapper.class);
    assertEquals("someValue", deserializedObject.someConstantStringInstanceField);
  }

  @Test
  public void testGsonWithLowerCaseUnderscorePolicySerialization() {
    Gson gson =
        builder.setFieldNamingPolicy(FieldNamingPolicy.LOWER_CASE_WITH_UNDERSCORES).create();
    StringWrapper target = new StringWrapper("blah");
    assertEquals("{\"some_constant_string_instance_field\":\""
                + target.someConstantStringInstanceField
                + "\"}", gson.toJson(target));
  }

  @Test
  public void testGsonWithLowerCaseUnderscorePolicyDeserialization() {
    Gson gson =
        builder.setFieldNamingPolicy(FieldNamingPolicy.LOWER_CASE_WITH_UNDERSCORES).create();
    String target = "{\"some_constant_string_instance_field\":\"someValue\"}";
    StringWrapper deserializedObject = gson.fromJson(target, StringWrapper.class);
    assertEquals("someValue", deserializedObject.someConstantStringInstanceField);
  }

  @Test
  public void testGsonWithSerializedNameFieldNamingPolicySerialization() {
    Gson gson = builder.create();
    ClassWithSerializedNameFields expected = new ClassWithSerializedNameFields(5, 6);
    String actual = gson.toJson(expected);
    assertEquals(expected.getExpectedJson(), actual);
  }

  @Test
  public void testGsonWithSerializedNameFieldNamingPolicyDeserialization() {
    Gson gson = builder.create();
    ClassWithSerializedNameFields expected = new ClassWithSerializedNameFields(5, 7);
    ClassWithSerializedNameFields actual =
        gson.fromJson(expected.getExpectedJson(), ClassWithSerializedNameFields.class);
    assertEquals(expected.f, actual.f);
  }

  @Test
  public void testGsonDuplicateNameUsingSerializedNameFieldNamingPolicySerialization() {
    Gson gson = builder.create();
    ClassWithDuplicateFields target = new ClassWithDuplicateFields(10);
    var e = assertThrows(IllegalArgumentException.class, () -> gson.toJson(target));
    assertEquals("Class com.google.gson.functional.NamingPolicyTest$ClassWithDuplicateFields declares"
                + " multiple JSON fields named 'a'; conflict is caused by fields"
                + " com.google.gson.functional.NamingPolicyTest$ClassWithDuplicateFields#a and"
                + " com.google.gson.functional.NamingPolicyTest$ClassWithDuplicateFields#b\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#duplicate-fields", e.getMessage());
  }

  @Test
  public void testGsonDuplicateNameDueToBadNamingPolicy() {
    Gson gson = builder.setFieldNamingStrategy(f -> "x").create();

    ClassWithTwoFields value = new ClassWithTwoFields();
    var e = assertThrows(IllegalArgumentException.class, () -> gson.toJson(value));
    assertEquals("Class com.google.gson.functional.NamingPolicyTest$ClassWithTwoFields declares multiple"
                + " JSON fields named 'x'; conflict is caused by fields"
                + " com.google.gson.functional.NamingPolicyTest$ClassWithTwoFields#a and"
                + " com.google.gson.functional.NamingPolicyTest$ClassWithTwoFields#b\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#duplicate-fields", e.getMessage());
  }

  @Test
  public void testGsonWithUpperCamelCaseSpacesPolicySerialization() {
    Gson gson =
        builder.setFieldNamingPolicy(FieldNamingPolicy.UPPER_CAMEL_CASE_WITH_SPACES).create();
    StringWrapper target = new StringWrapper("blah");
    assertEquals("{\"Some Constant String Instance Field\":\""
                + target.someConstantStringInstanceField
                + "\"}", gson.toJson(target));
  }

  @Test
  public void testGsonWithUpperCamelCaseSpacesPolicyDeserialization() {
    Gson gson =
        builder.setFieldNamingPolicy(FieldNamingPolicy.UPPER_CAMEL_CASE_WITH_SPACES).create();
    String target = "{\"Some Constant String Instance Field\":\"someValue\"}";
    StringWrapper deserializedObject = gson.fromJson(target, StringWrapper.class);
    assertEquals("someValue", deserializedObject.someConstantStringInstanceField);
  }

  @Test
  public void testGsonWithUpperCaseUnderscorePolicySerialization() {
    Gson gson =
        builder.setFieldNamingPolicy(FieldNamingPolicy.UPPER_CASE_WITH_UNDERSCORES).create();
    StringWrapper target = new StringWrapper("blah");
    assertEquals("{\"SOME_CONSTANT_STRING_INSTANCE_FIELD\":\""
                + target.someConstantStringInstanceField
                + "\"}", gson.toJson(target));
  }

  @Test
  public void testGsonWithUpperCaseUnderscorePolicyDeserialization() {
    Gson gson =
        builder.setFieldNamingPolicy(FieldNamingPolicy.UPPER_CASE_WITH_UNDERSCORES).create();
    String target = "{\"SOME_CONSTANT_STRING_INSTANCE_FIELD\":\"someValue\"}";
    StringWrapper deserializedObject = gson.fromJson(target, StringWrapper.class);
    assertEquals("someValue", deserializedObject.someConstantStringInstanceField);
  }

  @Test
  public void testDeprecatedNamingStrategy() {
    Gson gson = builder.setFieldNamingStrategy(new UpperCaseNamingStrategy()).create();
    ClassWithDuplicateFields target = new ClassWithDuplicateFields(10);
    String actual = gson.toJson(target);
    assertEquals("{\"A\":10}", actual);
  }

  @Test
  public void testComplexFieldNameStrategy() {
    Gson gson = new Gson();
    String json = gson.toJson(new ClassWithComplexFieldName(10));
    String escapedFieldName = "@value\\\"_s$\\\\";
    assertEquals("{\"" + escapedFieldName + "\":10}", json);

    ClassWithComplexFieldName obj = gson.fromJson(json, ClassWithComplexFieldName.class);
    assertEquals(10, obj.value);
  }

  /** http://code.google.com/p/google-gson/issues/detail?id=349 */
  @Test
  public void testAtSignInSerializedName() {
    assertEquals("{\"@foo\":\"bar\"}", new Gson().toJson(new AtName()));
  }

  @Test
  public void testGsonWithNameDeserialization() {
    Gson gson =
        builder
            .setFieldNamingStrategy(
                new FieldNamingStrategy() {

                  @Override
                  public String translateName(Field f) {
                    return "primary-name";
                  }

                  @Override
                  public List<String> alternateNames(Field f) {
                    return List.of("alternate-name");
                  }
                })
            .create();
    String target = "{\"primary-name\":\"someValue\"}";
    StringWrapper deserializedObject = gson.fromJson(target, StringWrapper.class);
    assertEquals("someValue", deserializedObject.someConstantStringInstanceField);
  }

  @Test
  public void testGsonWithAlternateNamesDeserialization() {
    Gson gson =
        builder
            .setFieldNamingStrategy(
                new FieldNamingStrategy() {

                  @Override
                  public String translateName(Field f) {
                    return "primary-name";
                  }

                  @Override
                  public List<String> alternateNames(Field f) {
                    return List.of("alternate-name");
                  }
                })
            .create();
    String target = "{\"alternate-name\":\"someValue\"}";
    StringWrapper deserializedObject = gson.fromJson(target, StringWrapper.class);
    assertEquals("someValue", deserializedObject.someConstantStringInstanceField);
  }

  @Test
  public void testGsonWithAlternateNamesSerialization() {
    Gson gson =
        builder
            .setFieldNamingStrategy(
                new FieldNamingStrategy() {

                  @Override
                  public String translateName(Field f) {
                    return "some-constant-string-instance-field";
                  }

                  @Override
                  public List<String> alternateNames(Field f) {
                    return List.of("alternate-name");
                  }
                })
            .create();
    StringWrapper target = new StringWrapper("blah");
    assertEquals("{\"some-constant-string-instance-field\":\""
                + target.someConstantStringInstanceField
                + "\"}", gson.toJson(target));
  }

  static final class AtName {
    @SerializedName("@foo")
    String f = "bar";
  }

  private static final class UpperCaseNamingStrategy implements FieldNamingStrategy {
    @Override
    public String translateName(Field f) {
      return f.getName().toUpperCase(Locale.ROOT);
    }
  }

  @SuppressWarnings("unused")
  private static class ClassWithDuplicateFields {
    Integer a;

    @SerializedName("a")
    Double b;

    ClassWithDuplicateFields(Integer a) {
      this(a, null);
    }

    ClassWithDuplicateFields(Double b) {
      this(null, b);
    }

    ClassWithDuplicateFields(Integer a, Double b) {
      this.a = a;
      this.b = b;
    }
  }

  private static class ClassWithComplexFieldName {
    @SerializedName("@value\"_s$\\")
    final long value;

    ClassWithComplexFieldName(long value) {
      this.value = value;
    }
  }

  @SuppressWarnings("unused")
  private static class ClassWithTwoFields {
    int a;
    int b;

    ClassWithTwoFields() {}
  }
}
