package com.example.tests;

import org.openqa.selenium.WebDriver;

public class BaseTest {
    protected WebDriver driver;
    protected String baseUrl = "https://www.saucedemo.com";
    protected YamlTestData testData = new YamlTestData("src/test/resources/testdata.yaml");

    protected Object[][] yamlDataProvider(String key) {
        return testData.asObjectMatrix(key);
    }
}
