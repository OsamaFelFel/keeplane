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
import com.google.gson.annotations.Expose;
import com.google.gson.internal.Excluder;
import java.lang.reflect.Field;
import org.junit.jupiter.api.Test;

/**
 * Unit tests for GsonBuilder.REQUIRE_EXPOSE_DESERIALIZE.
 *
 * @author Joel Leitch
 */
public class ExposeAnnotationExclusionStrategyTest {
  private Excluder excluder = Excluder.DEFAULT.excludeFieldsWithoutExposeAnnotation();

  private void assertIncludesClass(Class<?> c) {
    assertFalse(excluder.excludeClass(c, true));
    assertFalse(excluder.excludeClass(c, false));
  }

  private void assertIncludesField(Field f) {
    assertFalse(excluder.excludeField(f, true));
    assertFalse(excluder.excludeField(f, false));
  }

  private void assertExcludesField(Field f) {
    assertTrue(excluder.excludeField(f, true));
    assertTrue(excluder.excludeField(f, false));
  }

  @Test
  public void testNeverSkipClasses() {
    assertIncludesClass(MockObject.class);
  }

  @Test
  public void testSkipNonAnnotatedFields() throws Exception {
    Field f = createFieldAttributes("hiddenField");
    assertExcludesField(f);
  }

  @Test
  public void testSkipExplicitlySkippedFields() throws Exception {
    Field f = createFieldAttributes("explicitlyHiddenField");
    assertExcludesField(f);
  }

  @Test
  public void testNeverSkipExposedAnnotatedFields() throws Exception {
    Field f = createFieldAttributes("exposedField");
    assertIncludesField(f);
  }

  @Test
  public void testNeverSkipExplicitlyExposedAnnotatedFields() throws Exception {
    Field f = createFieldAttributes("explicitlyExposedField");
    assertIncludesField(f);
  }

  @Test
  public void testDifferentSerializeAndDeserializeField() throws Exception {
    Field f = createFieldAttributes("explicitlyDifferentModeField");
    assertFalse(excluder.excludeField(f, true));
    assertTrue(excluder.excludeField(f, false));
  }

  private static Field createFieldAttributes(String fieldName) throws Exception {
    return MockObject.class.getDeclaredField(fieldName);
  }

  @SuppressWarnings("unused")
  private static class MockObject {
    @Expose final int exposedField = 0;

    @Expose(serialize = true, deserialize = true)
    final int explicitlyExposedField = 0;

    @Expose(serialize = false, deserialize = false)
    final int explicitlyHiddenField = 0;

    @Expose(serialize = true, deserialize = false)
    final int explicitlyDifferentModeField = 0;

    final int hiddenField = 0;
  }
}
