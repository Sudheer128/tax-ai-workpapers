import React, { useEffect, useState } from "react";
import { Pressable, ScrollView, Text } from "react-native";
import { CAPTURE_LANGUAGES } from "../lib/languages";
import { getSecret, KEYS, setSecret } from "../lib/secure";
import { useTheme } from "../theme/ThemeContext";
import { P } from "./ui";

/** Language hint for multilingual capture (F-016); remembered on the device. */
export function useCaptureLanguage(): [string, (v: string) => void] {
  const [lang, setLang] = useState("");
  useEffect(() => {
    getSecret(KEYS.language).then((v) => v !== null && setLang(v), () => {});
  }, []);
  return [lang, (v: string) => {
    setLang(v);
    void setSecret(KEYS.language, v);
  }];
}

export function LanguagePicker({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const t = useTheme();
  return (
    <>
      <P muted>Document language (helps OCR)</P>
      <ScrollView horizontal showsHorizontalScrollIndicator={false} style={{ marginVertical: 8 }}>
        {CAPTURE_LANGUAGES.map((l) => {
          const on = l.code === value;
          return (
            <Pressable
              key={l.code || "auto"}
              onPress={() => onChange(l.code)}
              accessibilityRole="radio"
              accessibilityState={{ selected: on }}
              style={{
                borderWidth: 1,
                borderColor: on ? t.primary : t.border,
                backgroundColor: on ? t.primary : t.card,
                borderRadius: 999,
                paddingHorizontal: 12,
                paddingVertical: 6,
                marginRight: 6,
              }}
            >
              <Text style={{ color: on ? t.onPrimary : t.text }}>{l.label}</Text>
            </Pressable>
          );
        })}
      </ScrollView>
    </>
  );
}
