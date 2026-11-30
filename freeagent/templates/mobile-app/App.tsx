import { useState } from "react";
import {
  FlatList,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  SafeAreaView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { StatusBar } from "expo-status-bar";

type Task = { id: string; text: string; done: boolean };

export default function App() {
  const [tasks, setTasks] = useState<Task[]>([]);
  const [draft, setDraft] = useState("");

  const addTask = () => {
    const text = draft.trim();
    if (!text) return;
    setTasks((prev) => [{ id: String(Date.now()), text, done: false }, ...prev]);
    setDraft("");
  };

  const toggle = (id: string) =>
    setTasks((prev) => prev.map((t) => (t.id === id ? { ...t, done: !t.done } : t)));

  return (
    <SafeAreaView style={styles.safe}>
      <StatusBar style="light" />
      <KeyboardAvoidingView
        style={styles.container}
        behavior={Platform.OS === "ios" ? "padding" : undefined}
      >
        <Text style={styles.title}>Tasks</Text>
        <View style={styles.row}>
          <TextInput
            style={styles.input}
            placeholder="Add a task"
            placeholderTextColor="#8b93ad"
            value={draft}
            onChangeText={setDraft}
            onSubmitEditing={addTask}
            returnKeyType="done"
          />
          <Pressable style={styles.add} onPress={addTask} accessibilityRole="button">
            <Text style={styles.addText}>Add</Text>
          </Pressable>
        </View>
        <FlatList
          data={tasks}
          keyExtractor={(item) => item.id}
          contentContainerStyle={styles.list}
          ListEmptyComponent={<Text style={styles.empty}>Nothing yet. Add your first task.</Text>}
          renderItem={({ item }) => (
            <Pressable
              style={styles.item}
              onPress={() => toggle(item.id)}
              accessibilityRole="checkbox"
              accessibilityState={{ checked: item.done }}
            >
              <Text style={[styles.itemText, item.done && styles.done]}>{item.text}</Text>
            </Pressable>
          )}
        />
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: "#0b1020" },
  container: { flex: 1, padding: 20, gap: 16 },
  title: { color: "#e8ecf8", fontSize: 30, fontWeight: "700", marginTop: 8 },
  row: { flexDirection: "row", gap: 10 },
  input: {
    flex: 1,
    backgroundColor: "#141a2e",
    color: "#e8ecf8",
    borderRadius: 12,
    paddingHorizontal: 14,
    paddingVertical: 12,
    fontSize: 16,
  },
  add: { backgroundColor: "#6ea8fe", borderRadius: 12, paddingHorizontal: 18, justifyContent: "center" },
  addText: { color: "#04122e", fontWeight: "700", fontSize: 16 },
  list: { gap: 10, paddingVertical: 8 },
  item: { backgroundColor: "#141a2e", borderRadius: 12, padding: 16 },
  itemText: { color: "#e8ecf8", fontSize: 16 },
  done: { color: "#8b93ad", textDecorationLine: "line-through" },
  empty: { color: "#8b93ad", textAlign: "center", marginTop: 40 },
});
